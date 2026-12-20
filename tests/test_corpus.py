"""语料仓库的守卫。运行：python3 -m unittest discover -s tests -v

分两类：
- 不依赖原始文件的（登记表结构、生成物与登记表一致、重排规则的固定样例），任何机器都能跑；
- 依赖 raw/ 的（sha256、重新抽取逐字比对、清洗规则命中数），raw/ 不在 git 里，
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


def _strip_markup(md: str) -> str:
    body = md.split("\n---\n", 1)[1]
    body = re.sub(r"<!--.*?-->", "", body)
    return re.sub(r"\s", "", body)


class ManifestTest(unittest.TestCase):
    def test_has_sources_of_every_kind(self):
        self.assertEqual({s.kind for s in SOURCES}, set(Kind))

    def test_every_extracted_source_has_text_and_no_orphans(self):
        self.assertGreater(len(EXTRACTED), 0)
        expected = {s.text_path.name for s in EXTRACTED}
        actual = {p.name for p in corpus.TEXT_DIR.glob("*.md")}
        self.assertGreater(len(actual), 0, "corpus/text 下一个文件都没扫到")
        self.assertEqual(actual, expected, "生成物与登记表的 extracted 条目不一一对应")

    def test_pending_sources_have_no_text(self):
        for s in SOURCES:
            if s.status is not Status.EXTRACTED:
                self.assertFalse(s.text_path.exists(), f"{s.id} 状态是 {s.status.value} 却有文本")


class GeneratedTextTest(unittest.TestCase):
    def test_front_matter_matches_manifest(self):
        for s in EXTRACTED:
            with self.subTest(s.id):
                fm = corpus.parse_front_matter(s.text_path.read_text(encoding="utf-8"))
                self.assertEqual(fm["id"], s.id)
                self.assertEqual(fm["source_sha256"], s.sha256, "原始文件换了，生成物过期")

    def test_page_markers_are_complete_and_ordered(self):
        for s in EXTRACTED:
            with self.subTest(s.id):
                text = s.text_path.read_text(encoding="utf-8")
                pages = [int(n) for n in corpus.PAGE_MARKER_PATTERN.findall(text)]
                self.assertEqual(pages, list(range(1, corpus.parse_front_matter(text)["pages"] + 1)))

    def test_texts_are_not_trivially_small(self):
        # 下限按体裁定：书 5 万字、文章 2 千字。远低于此多半是抽成了空页或清洗规则切过头。
        floor = {Kind.BOOK: 50_000, Kind.ARTICLE: 2_000}
        for s in EXTRACTED:
            with self.subTest(s.id):
                n = len(_strip_markup(s.text_path.read_text(encoding="utf-8")))
                self.assertGreater(n, floor[s.kind])


class ReflowRuleTest(unittest.TestCase):
    """重排规则的固定样例。行宽 30 个汉字 = 60 半角。"""

    FULL = "这" * 30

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
        for s in EXTRACTED:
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
