"""语料仓库的守卫。运行：python3 -m unittest discover -s tests -v

分两类：
- 不依赖原始文件的（登记表结构、生成物与登记表一致、由 ocr/asr 中间结果重新排版逐字比对、规则的固定样例），
  任何机器都能跑；
- 依赖 raw/ 的（sha256、从 PDF 重新抽取逐字比对、清洗规则命中数），raw/ 不在 git 里，
  缺文件时这些用例 skip 并写明原因——在有原始文件的那台机器上应全部通过。
"""
import re
import shutil
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import corpus  # noqa: E402
from corpus import Kind, Status  # noqa: E402

SOURCES = corpus.load_sources()
EXTRACTED = [s for s in SOURCES if s.status is Status.EXTRACTED]
EXTRACTED_PDF = [s for s in EXTRACTED if s.path.suffix == ".pdf"]
WITH_TEXT = [s for s in SOURCES if s.has_text]
BUILT = [s for s in SOURCES if s.status in (Status.OCRED, Status.TRANSCRIBED)]
PAGED = [s for s in WITH_TEXT if s.status in (Status.EXTRACTED, Status.OCRED)]


def _strip_markup(md: str) -> str:
    body = md.split("\n---\n", 1)[1]
    body = re.sub(r"<!--.*?-->", "", body)
    return re.sub(r"\s", "", body)


def _names(directory: Path, pattern: str) -> set[str]:
    return {p.name for p in directory.glob(pattern)}


class ManifestTest(unittest.TestCase):
    def test_has_sources_of_every_kind(self):
        self.assertEqual({s.kind for s in SOURCES}, set(Kind))

    def test_outputs_match_manifest_one_to_one(self):
        # 先断言登记表里至少有一个已完成条目，再逐目录比对集合：目录搬走或改名时，空集合不能让这条测试静默变绿。
        # 视频的三层识别结果（asr / hardsub / screen）都跑完才把 status 改为 transcribed，所以三层都按这个状态判定。
        cases = [
            (corpus.TEXT_DIR, "*.md", {s.text_path.name for s in WITH_TEXT}
             | {s.screen_text_path.name for s in SOURCES if s.status is Status.TRANSCRIBED and s.onscreen_fps}),
            (corpus.SCREEN_DIR, "*.jsonl", {s.screen_path.name for s in SOURCES if s.status is Status.TRANSCRIBED and s.onscreen_fps}),
            (corpus.OCR_DIR, "*.jsonl", {s.ocr_path.name for s in SOURCES if s.status is Status.OCRED}),
            (corpus.ASR_DIR, "*.jsonl", {s.asr_path.name for s in SOURCES if s.status is Status.TRANSCRIBED}),
            (corpus.SRT_DIR, "*.srt",
             {s.srt_path.name for s in SOURCES if s.status is Status.TRANSCRIBED}
             | {s.hardsub_srt_path.name for s in SOURCES if s.status is Status.TRANSCRIBED and s.hardsub_band}),
            (corpus.HARDSUB_DIR, "*.jsonl", {s.hardsub_path.name for s in SOURCES if s.status is Status.TRANSCRIBED and s.hardsub_band}),
            (corpus.COMPARE_DIR, "*.md",
             {s.compare_path.name for s in SOURCES if s.status is Status.TRANSCRIBED and s.hardsub_band}),
        ]
        self.assertGreater(sum(len(e) for _, _, e in cases), 0, "登记表里一个已完成的条目都没有")
        for directory, pattern, expected in cases:
            with self.subTest(str(directory.relative_to(corpus.ROOT))):
                actual = _names(directory, pattern)
                # 某一类还没有完成的条目时（如视频都在转写中），目录里也不该有东西；有完成条目时必须逐一对上。
                self.assertEqual(actual, expected, "生成物与登记表不一一对应")

    def test_no_partial_files_left(self):
        leftovers = list(corpus.ROOT.glob("corpus/**/*.partial"))
        self.assertEqual(leftovers, [], "识别中途中断留下的半成品")

    def test_pending_sources_have_no_text(self):
        for s in SOURCES:
            if not s.has_text:
                self.assertFalse(s.text_path.exists(), f"{s.id} 状态是 {s.status.value} 却有文本")


class GeminiMappingTest(unittest.TestCase):
    """docs/gemini-schema-mapping.md：外部 Gemini 总表 M01–M39 与仓库 id 的对照，id 改名或表格被截断时要红。"""
    DOC = corpus.ROOT / "docs" / "gemini-schema-mapping.md"

    def _rows(self) -> list[str]:
        return re.findall(r"^\| (M\d\d) \|.*$", self.DOC.read_text(encoding="utf-8"), re.M)

    def test_every_m_number_has_exactly_one_row(self):
        rows = self._rows()
        self.assertEqual(sorted(rows), [f"M{i:02d}" for i in range(1, 40)])

    def test_every_referenced_id_is_registered(self):
        # 只按类型前缀认 id、不限定后面的字符：id 里混进大写或别的字符时也要被扫到并报错，而不是静默跳过。
        text = self.DOC.read_text(encoding="utf-8")
        ids = set(re.findall(r"`((?:book|article|video|image)-[^`]*)`", text))
        self.assertGreater(len(ids), 0, "对照表里一个仓库 id 都没扫到")
        self.assertEqual(ids - {s.id for s in SOURCES}, set(), "对照表引用了登记表里没有的 id")

    def test_repo_id_cell_is_dash_or_ids(self):
        registered = {s.id for s in SOURCES}
        rows = re.findall(r"^\| (M\d\d) \| [^|]* \| ([^|]*) \|", self.DOC.read_text(encoding="utf-8"), re.M)
        self.assertEqual(len(rows), 39)
        for m, cell in rows:
            with self.subTest(m):
                cell = cell.strip()
                if cell == "—":
                    continue
                tokens = cell.split()
                self.assertTrue(all(t.startswith("`") and t.endswith("`") for t in tokens), f"{m} 的仓库 id 格要么写 —，要么只写反引号 id")
                self.assertLessEqual({t.strip("`") for t in tokens}, registered)


class GeneratedTextTest(unittest.TestCase):
    def test_front_matter_matches_manifest(self):
        for s in WITH_TEXT:
            with self.subTest(s.id):
                fm = corpus.parse_front_matter(s.text_path.read_text(encoding="utf-8"))
                self.assertEqual(fm["id"], s.id)
                self.assertEqual(fm["source_sha256"], s.sha256, "原始文件换了，生成物过期")

    def test_page_markers_are_complete_and_ordered(self):
        for s in PAGED:
            with self.subTest(s.id):
                text = s.text_path.read_text(encoding="utf-8")
                pages = [int(n) for n in corpus.PAGE_MARKER_PATTERN.findall(text)]
                self.assertEqual(pages, list(range(1, corpus.parse_front_matter(text)["pages"] + 1)))

    def test_texts_are_not_trivially_small(self):
        # 下限按体裁定：书 5 万字、文章 2 千字、截图 20 字、视频每秒 0.5 字（正常语速约 4 字/秒，
        # 留足背景音乐、停顿的余量）。远低于此多半是抽成了空页、清洗切过头，或识别整段失败。
        floor = {Kind.BOOK: 50_000, Kind.ARTICLE: 2_000, Kind.IMAGE: 20}
        for s in WITH_TEXT:
            with self.subTest(s.id):
                text = s.text_path.read_text(encoding="utf-8")
                n = len(_strip_markup(text))
                if s.kind is Kind.VIDEO and not s.has_speech:
                    # 登记为没有人声：转写必须为空。哪天换模型、改参数转出了字，多半是在配乐上幻听，要回来看。
                    self.assertEqual(corpus.parse_front_matter(text)["segments"], 0)
                elif s.kind is Kind.VIDEO:
                    self.assertGreater(n, 0.5 * corpus.parse_front_matter(text)["duration"])
                else:
                    self.assertGreater(n, floor[s.kind])

    def test_built_outputs_are_identical_to_rebuild(self):
        # ocr/asr 的 jsonl 是识别原始结果，text/ 和 transcripts/ 由它确定性生成：重排一遍必须逐字一致。
        self.assertGreater(len(BUILT), 0)
        for s in BUILT:
            for path, text in corpus.build_outputs(s).items():
                with self.subTest(str(path.relative_to(corpus.ROOT))):
                    self.assertEqual(text, path.read_text(encoding="utf-8"))


class OcrLayoutRuleTest(unittest.TestCase):
    """OCR 排版规则的固定样例：字高 40，左边界 300，右边界 1400，行距 75。"""

    @staticmethod
    def line(y, text, x0=300, x1=1400, score=0.99):
        return [x0, y, x1, y + 40, text, score]

    def page(self, lines):
        return {"page": 1, "width": 1654, "height": 2341, "lines": lines}

    def test_indent_and_short_line_split_paragraphs(self):
        lines = [
            self.line(300, "段一第一行", x0=380),
            self.line(375, "段一第二行。", x1=900),
            self.line(450, "段二第一行", x0=380),
            self.line(525, "段二第二行"),
        ]
        self.assertEqual(corpus.ocr_page_lines(self.page(lines), strip_running=False),
                         ["段一第一行段一第二行。", "段二第一行段二第二行"])

    def test_large_gap_starts_paragraph(self):
        lines = [self.line(300, "小标题"), self.line(450, "正文")]
        self.assertEqual(corpus.ocr_page_lines(self.page(lines), strip_running=False), ["小标题", "正文"])

    def test_running_header_and_page_number_dropped_only_for_books(self):
        lines = [self.line(180, "雷军·创业没有时间表", x1=640), self.line(300, "正文"),
                 self.line(2160, "002", x0=1330, x1=1390)]
        self.assertEqual(corpus.ocr_page_lines(self.page(lines), strip_running=True), ["正文"])
        self.assertEqual(len(corpus.ocr_page_lines(self.page(lines), strip_running=False)), 3)

    def test_tall_cover_title_at_top_is_kept(self):
        lines = [[1272, 114, 1480, 581, "雷军", 0.99], self.line(1000, "正文")]
        self.assertIn("雷军", corpus.ocr_page_lines(self.page(lines), strip_running=True))

    def test_screenshot_right_edge_ignores_wide_ui_line(self):
        # 状态栏比正文宽：按最大值算右边界，正文每行都像没写满；截图用 0.8 分位才能把正文接成一段。
        lines = [self.line(100, "18:34 5G 40", x1=1600)] + [self.line(300 + 75 * i, f"正文{i}") for i in range(5)]
        page = self.page(lines)
        self.assertEqual(len(corpus.ocr_page_lines(page, strip_running=False, right_quantile=1.0)), 6)
        self.assertEqual(corpus.ocr_page_lines(page, strip_running=False, right_quantile=0.8)[1:],
                         ["正文0正文1正文2正文3正文4"])

    def test_boxes_on_same_row_are_merged(self):
        lines = [self.line(300, "1", x0=300, x1=330), self.line(302, "创业如跳崖", x0=340)]
        self.assertEqual(corpus.ocr_page_lines(self.page(lines), strip_running=False), ["1创业如跳崖"])


class HardsubRuleTest(unittest.TestCase):
    META = {"fps": 2, "duration": 10.0}

    @staticmethod
    def frame(t, *texts, score=0.99):
        return {"t": t, "lines": [[0, i * 50, 500, i * 50 + 40, x, score] for i, x in enumerate(texts)]}

    def test_consecutive_similar_frames_merge_and_majority_wins(self):
        frames = [self.frame(1.0, "雷军说了一句话"), self.frame(1.5, "雷军説了一句话"), self.frame(2.0, "雷军说了一句话")]
        self.assertEqual(corpus.hardsub_cues(self.META, frames), [{"start": 1.0, "end": 2.5, "text": "雷军说了一句话"}])

    def test_gap_or_different_text_starts_new_cue(self):
        frames = [self.frame(1.0, "第一句"), self.frame(3.0, "第一句"), self.frame(3.5, "完全不同的话")]
        self.assertEqual([c["start"] for c in corpus.hardsub_cues(self.META, frames)], [1.0, 3.0, 3.5])

    def test_static_text_and_low_score_text_dropped(self):
        # 20 帧里有 5 帧出现「台标」（25% > 20%）→ 常驻文字；低分花字直接丢。
        frames = [self.frame(i / 2, "台标") for i in range(5)] + [self.frame(3.0, "对白"),
                                                                  self.frame(4.0, "花字", score=0.6)]
        self.assertEqual([c["text"] for c in corpus.hardsub_cues(self.META, frames)], ["对白"])

    def test_compare_assigns_each_word_once(self):
        segs = [{"words": [[0.0, 0.4, "你", 1], [0.4, 0.8, "好", 1], [1.0, 1.4, "再", 1], [1.4, 1.8, "见", 1]]}]
        cues = [{"start": 0.0, "end": 1.0, "text": "你好"}, {"start": 1.0, "end": 2.0, "text": "再见"}]
        rows = corpus.compare_rows(segs, cues)
        self.assertEqual([(r["asr"], r["similarity"]) for r in rows], [("你好", 1.0), ("再见", 1.0)])


class UpscaleMergeRuleTest(unittest.TestCase):
    def test_new_box_added_better_box_replaces_similar_box_kept(self):
        page = {"lines": [[0, 0, 100, 20, "乱码xx", 0.74], [0, 50, 100, 70, "3162", 0.84], [0, 100, 50, 120, "甲", 0.98],
                          [60, 100, 100, 120, "乙", 0.99]],
                "lines_x2": [[0, 0, 100, 20, "正确副标题", 0.87], [0, 50, 100, 70, "316亿", 0.83],
                             [0, 100, 100, 120, "甲乙", 0.96], [0, 150, 100, 170, "新认出的小字", 0.77]]}
        texts = sorted(b[4] for b in corpus.merge_upscaled(page))
        self.assertEqual(texts, sorted(["正确副标题", "3162", "甲", "乙", "新认出的小字"]))

    def test_higher_score_but_fewer_chars_or_single_char_rejected(self):
        page = {"lines": [[0, 0, 100, 20, "99元", 0.75]],
                "lines_x2": [[0, 0, 100, 20, "99", 0.92], [0, 50, 10, 70, "一", 0.95]]}
        self.assertEqual([b[4] for b in corpus.merge_upscaled(page)], ["99元"])

    def test_page_without_upscaled_pass_unchanged(self):
        page = {"lines": [[0, 0, 10, 10, "书页", 0.9]]}
        self.assertEqual(corpus.merge_upscaled(page), [[0, 0, 10, 10, "书页", 0.9]])


class ScreenRuleTest(unittest.TestCase):
    META = {"fps": 1, "duration": 100.0}

    @staticmethod
    def frame(t, *texts, y0=100):
        return {"t": t, "width": 848, "height": 480,
                "lines": [[0, y0 + i * 30, 400, y0 + i * 30 + 20, x, 0.99] for i, x in enumerate(texts)]}

    def test_fading_transition_splits_screens_and_keeps_fullest_frame(self):
        frames = [self.frame(1, "邮件一", "邮件二"), self.frame(2, "邮件一", "邮件二", "邮件三"),
                  self.frame(3, "邮件三", "新画面甲", "新画面乙", "新画面丙"), self.frame(4, "新画面甲", "新画面乙", "新画面丙")]
        shots = corpus.screens(self.META, frames, None)
        self.assertEqual([(s["start"], s["end"]) for s in shots], [(1, 3.0), (3, 5.0)])
        self.assertEqual([b[4] for b in shots[0]["frame"]["lines"]], ["邮件一", "邮件二", "邮件三"])

    def test_animated_watermark_variants_removed_as_one_cluster(self):
        # 水印在右上角，逐帧识别成不同残缺写法，单看每种都不到 20%；画面中部每帧换一句不同的正文，不受影响。
        variants = ["鹤林文bilibili", "鹤林文bil", "鹤林文l", "鹤林文", "鹤林文bilbi"]
        bodies = ["发布会定在八月", "首席科学家任命", "研发投入上亿元", "为发烧而生", "供应链改由我管",
                  "精品战略", "米粉节当天", "十周年演讲", "董事会决定", "印度市场第一"]
        frames = [{"t": t * 2, "width": 848, "height": 480,
                   "lines": [[700, 10, 840, 40, variants[t % 5], 0.95], [100, 200, 500, 230, bodies[t], 0.99]]}
                  for t in range(10)]
        shots = corpus.screens({"fps": 1, "duration": 20.0}, frames, None)
        texts = [b[4] for sh in shots for b in sh["frame"]["lines"]]
        self.assertEqual(texts, bodies)

    def test_single_frame_fly_in_fragment_dropped(self):
        frames = [self.frame(1, "绘制全球"), self.frame(3, "绘制全球互联网成长轨迹"), self.frame(4, "绘制全球互联网成长轨迹"),
                  self.frame(6, "单独一帧但内容独立")]
        shots = corpus.screens(self.META, frames, None)
        self.assertEqual([b[4] for sh in shots for b in sh["frame"]["lines"]], ["绘制全球互联网成长轨迹", "单独一帧但内容独立"])

    def test_subtitle_band_excluded(self):
        frames = [self.frame(1, "图文"), self.frame(1, "对白字幕", y0=420)]
        frames = [{**frames[0], "lines": frames[0]["lines"] + frames[1]["lines"]}]
        shots = corpus.screens(self.META, frames, (0.83, 0.91))
        self.assertEqual([b[4] for b in shots[0]["frame"]["lines"]], ["图文"])


class AsrRenderRuleTest(unittest.TestCase):
    def test_half_width_punct_after_cjk_becomes_full_width(self):
        self.assertEqual(corpus.normalize_asr_text("你好,世界?ok,1,000"), "你好，世界？ok,1,000")

    def test_timestamps(self):
        self.assertEqual(corpus._ts(3725.5, srt=True), "01:02:05,500")
        self.assertEqual(corpus._ts(65.4, srt=False), "00:01:05")

    def test_srt_and_low_confidence_flag(self):
        segs = [{"start": 0.0, "end": 1.5, "text": "第一句,", "avg_logprob": -0.2, "no_speech_prob": 0.9,
                 "words": [[0.0, 0.5, "第一", 0.99], [0.5, 1.5, "句,", 0.95]]},
                {"start": 1.5, "end": 3.0, "text": "听不清", "avg_logprob": -1.3, "no_speech_prob": 0.1, "words": []},
                {"start": 3.0, "end": 4.0, "text": "全策全力", "avg_logprob": -0.3, "no_speech_prob": 0.1,
                 "words": [[3.0, 3.5, "全策", 0.4], [3.5, 4.0, "全力", 0.9]]}]
        self.assertEqual(corpus.render_srt(segs[:2]),
                         "1\n00:00:00,000 --> 00:00:01,500\n第一句，\n\n2\n00:00:01,500 --> 00:00:03,000\n听不清\n")
        # 第一段 no_speech_prob 高但文字可靠，不算低置信；第三段逐字概率均值 0.65 < 0.7。
        self.assertEqual([corpus._is_low_conf(x) for x in segs], [False, True, True])


class WebTextRuleTest(unittest.TestCase):
    PAGE = """<html><body><div class="nav"><p>首页 法学</p></div>
<div id="content2"><div class="article-content big">
<p>\t<br /></p>
<p>\t任总：第一段，<b>加粗</b>也算同一段。</p>
<div>块里的字&nbsp;单独成段</div>
<p>第三段<br/>换行后另起一段</p>
</div></div>
<p>进入专题：华为</p><div class="article-content"><p>页面后面同名的推荐区</p></div></body></html>"""

    def test_html_takes_only_first_container_and_splits_on_blocks(self):
        self.assertEqual(corpus.html_paragraphs(self.PAGE, "article-content"),
                         ["任总：第一段，加粗也算同一段。", "块里的字 单独成段", "第三段", "换行后另起一段"])

    def test_html_without_container_fails(self):
        with self.assertRaises(ValueError):
            corpus.html_paragraphs(self.PAGE, "article-body")

    def test_markdown_kept_verbatim_so_tables_survive(self):
        md = "\r\n# 标题\r\n\r\n| 年份 | 营收 |\r\n| :-- | :-- |\r\n| 2018 | 1,749 |\r\n\r\n"
        self.assertEqual(corpus.markdown_body(md), "# 标题\n\n| 年份 | 营收 |\n| :-- | :-- |\n| 2018 | 1,749 |")

    def test_text_one_paragraph_per_line_with_fullwidth_indent_removed(self):
        self.assertEqual(corpus.text_paragraphs("标题\n\n　　问：怎么看？\n　　答：干就完了。\n"),
                         ["标题", "问：怎么看？", "答：干就完了。"])


class ReflowRuleTest(unittest.TestCase):
    """重排规则的固定样例。行宽 30 个汉字 = 60 半角。"""

    FULL = "这" * 30

    def test_near_full_line_without_sentence_end_joins(self):
        # 满行字数随标点挤压浮动，行尾放不下的英文词整个挪到下一行：「……被称作 / MIUI。」是同一段。
        near = "这" * 24 + "被称作"  # 宽 54：比满行 60 窄，但在 NEAR_FULL_SLACK 内
        pages = [[self.FULL, self.FULL, near, "MIUI。", self.FULL, "下一段。"]]
        out = corpus.reflow(pages).split("\n\n")
        self.assertEqual(out[1], self.FULL * 2 + near + "MIUI。")

    def test_near_full_line_before_short_heading_still_splits(self):
        attribution = "——雷军接受《中国企业家》" + "这" * 8 + "采访时如是说"  # 宽 52：比满行 60 窄，但在 NEAR_FULL_SLACK 内
        pages = [[self.FULL, attribution, "背景介绍", self.FULL, "正文。"]]
        out = corpus.reflow(pages).split("\n\n")
        self.assertEqual(out[1:3], [self.FULL + attribution, "背景介绍"])

    def test_icon_font_glyphs_ignored_at_line_end(self):
        # 网页打印的 PDF 行尾带图标字体的私用区字符，不能挡住句号的判断。
        line = "这" * 16 + "并不是重点。 \ue91a \ue916"  # 宽 50（私用区字符按 Ambiguous 计 2）：近满行
        pages = [[self.FULL, line, self.FULL, "下一段。"]]
        out = corpus.reflow(pages).split("\n\n")
        self.assertEqual(out[1:3], [self.FULL + line, self.FULL + "下一段。\n"])

    def test_full_lines_join_and_short_line_ends_paragraph(self):
        pages = [[self.FULL, self.FULL, "结尾。", self.FULL, "第二段。"]]
        out = corpus.reflow(pages).split("\n\n")
        self.assertEqual(out, ["<!-- p.1 -->", self.FULL * 2 + "结尾。", self.FULL + "第二段。\n"])

    def test_paragraph_spanning_pages_keeps_inline_marker(self):
        pages = [[self.FULL, self.FULL], ["续写。"]]
        out = corpus.reflow(pages)
        self.assertIn(self.FULL * 2 + "<!-- p.2 -->续写。", out)

    def test_empty_page_still_gets_marker(self):
        out = corpus.reflow([[self.FULL, "完。"], [], ["下一页。", self.FULL]])
        self.assertEqual(corpus.PAGE_MARKER_PATTERN.findall(out), ["1", "2", "3"])

    def test_join_spacing(self):
        self.assertEqual(corpus._join("Model", "Y"), "Model Y")  # 英文按词折行
        self.assertEqual(corpus._join("36", "0进入"), "360进入")  # 数字被折断，不补空格
        self.assertEqual(corpus._join("中文", "折行"), "中文折行")

    def test_page_number_only_dropped_at_page_end(self):
        pages = [["正文", "1987", "正文", "12"], ["2010年"]]
        self.assertEqual(corpus.drop_page_numbers(pages), [["正文", "1987", "正文"], ["2010年"]])

    def test_ambiguous_width_counts_as_full_width(self):
        self.assertEqual(corpus.visual_width("“雷”"), 6)
        self.assertEqual(corpus.visual_width("ab"), 2)


RAW_MISSING = [s.id for s in SOURCES if not s.path.exists()]
HAS_PDFTOTEXT = shutil.which("pdftotext") is not None


@unittest.skipIf(RAW_MISSING, f"raw/ 缺原始文件：{RAW_MISSING}")
class RawFileTest(unittest.TestCase):
    def test_sha256_matches_manifest(self):
        for s in SOURCES:
            with self.subTest(s.id):
                self.assertEqual(corpus.sha256_of(s.path), s.sha256)

    @unittest.skipUnless(HAS_PDFTOTEXT, "没装 pdftotext")
    def test_regenerated_text_is_identical(self):
        # 生成物不许手改：用原始文件重抽一遍必须逐字一致。
        for s in EXTRACTED:
            with self.subTest(s.id):
                text, _ = corpus.extract_text(s)
                self.assertEqual(text, s.text_path.read_text(encoding="utf-8"))

    @unittest.skipUnless(HAS_PDFTOTEXT, "没装 pdftotext")
    def test_reflow_loses_no_characters(self):
        # 重排只动换行，不增删字符：除去空白和锚点后，与清洗后的逐页文本完全相同。
        self.assertGreater(len(EXTRACTED_PDF), 0)
        for s in EXTRACTED_PDF:
            with self.subTest(s.id):
                pages = corpus.drop_page_numbers(corpus.pdf_pages(s.path))
                if s.clean is not None:
                    pages, _ = corpus.clean_article(pages, s.clean)
                expected = re.sub(r"\s", "", "".join("".join(p) for p in pages))
                self.assertEqual(_strip_markup(s.text_path.read_text(encoding="utf-8")), expected)

    @unittest.skipUnless(HAS_PDFTOTEXT, "没装 pdftotext")
    def test_every_clean_rule_matches(self):
        articles = [s for s in EXTRACTED if s.clean is not None]
        self.assertGreater(len(articles), 0)
        for s in articles:
            with self.subTest(s.id):
                pages = corpus.drop_page_numbers(corpus.pdf_pages(s.path))
                _, report = corpus.clean_article(pages, s.clean)
                self.assertTrue(report.body_found)
                self.assertNotIn(0, report.block_hits, "有 drop_blocks 规则一次都没命中")
                self.assertNotIn(0, report.line_hits, "有 drop_lines 规则一次都没命中")

    def test_duplicate_has_same_text_volume(self):
        # duplicate 的依据是「两份 PDF 去空白后字数相差不到 0.1%」（逐字 diff 过，只差目录位置和一行版权声明）。
        # 必须去空白再比：两种 calibre 转换的折行与空格不同，含空白时差 0.3%。
        def volume(path):
            return sum(len(re.sub(r"\s", "", "".join(p))) for p in corpus.pdf_pages(path))

        by_id = {s.id: s for s in SOURCES}
        dups = [s for s in SOURCES if s.status is Status.DUPLICATE]
        self.assertGreater(len(dups), 0)
        for s in dups:
            with self.subTest(s.id):
                a, b = volume(s.path), volume(by_id[s.duplicate_of].path)
                self.assertLess(abs(a - b) / b, 0.001)


if __name__ == "__main__":
    unittest.main()
