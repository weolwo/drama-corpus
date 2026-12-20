#!/usr/bin/env python3
"""语料流水线：sources.toml（登记）→ raw/（原始文件，本机）→ corpus/（生成物）。

    有文字层的 PDF：raw → pdftotext → corpus/text/<id>.md                       （extract）
    扫描件、截图：  raw → scripts/ocr.py → corpus/ocr/<id>.jsonl → corpus/text/<id>.md      （build）
    视频：          raw → scripts/transcribe.py → corpus/asr/<id>.jsonl → corpus/text/<id>.md
                                                                     + corpus/transcripts/<id>.srt（build）

本文件只用标准库；extract 依赖 poppler 的 pdftotext。OCR 和转写要模型，在 .venv 里跑（见 requirements.in）。

    python3 scripts/corpus.py status            # 各素材当前状态
    python3 scripts/corpus.py verify            # 按 sha256 核对 raw/ 下的原始文件
    python3 scripts/corpus.py extract [--id X]  # 从 PDF 文字层重新生成
    python3 scripts/corpus.py build [--id X]    # 从 ocr/asr 的 jsonl 重新生成

corpus/ 下全是生成物：要改内容就改规则（sources.toml 的 clean.*，或本文件的排版逻辑）再重新生成，
不要手改——tests 会重新生成一遍逐字比对。
"""
from __future__ import annotations

import argparse
import dataclasses
import difflib
import enum
import hashlib
import html.parser
import json
import re
import subprocess
import sys
import tomllib
import unicodedata
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = ROOT / "sources.toml"
TEXT_DIR = ROOT / "corpus" / "text"
OCR_DIR = ROOT / "corpus" / "ocr"
ASR_DIR = ROOT / "corpus" / "asr"
SRT_DIR = ROOT / "corpus" / "transcripts"
HARDSUB_DIR = ROOT / "corpus" / "hardsub"
COMPARE_DIR = ROOT / "corpus" / "compare"
SCREEN_DIR = ROOT / "corpus" / "screen"

ID_PATTERN = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
PAGE_MARKER = "<!-- p.{} -->"
PAGE_MARKER_PATTERN = re.compile(r"<!-- p\.(\d+) -->")


class Status(enum.Enum):
    EXTRACTED = "extracted"
    NEEDS_OCR = "needs_ocr"
    NEEDS_ASR = "needs_asr"
    OCRED = "ocred"              # 已 OCR：corpus/ocr/<id>.jsonl → corpus/text/<id>.md
    TRANSCRIBED = "transcribed"  # 已转写：corpus/asr/<id>.jsonl → corpus/text/<id>.md + .srt
    DUPLICATE = "duplicate"


class Kind(enum.Enum):
    BOOK = "book"
    ARTICLE = "article"
    VIDEO = "video"
    IMAGE = "image"


class Perspective(enum.Enum):
    SELF = "当事人自述"
    BIOGRAPHY = "第三方传记"
    ANALYSIS = "外国学者分析"
    MEDIA_OPINION = "媒体观点"
    UNVERIFIED = "网传未证实"
    OFFICIAL = "官方纪录"


@dataclasses.dataclass(frozen=True)
class CleanRules:
    """网页文章的清洗规则。只对 sha256 钉死的那一份 PDF 成立。"""

    body_start: re.Pattern
    body_end: re.Pattern
    drop_blocks: tuple[tuple[re.Pattern, re.Pattern], ...]
    drop_lines: tuple[re.Pattern, ...]


@dataclasses.dataclass(frozen=True)
class Source:
    id: str
    title: str
    kind: Kind
    perspective: Perspective
    path: Path
    sha256: str
    status: Status
    duplicate_of: str | None
    clean: CleanRules | None
    hardsub_band: tuple[float, float] | None  # 画面字幕的纵向区域（占画面高度比例）；None = 没有压制字幕
    onscreen_fps: int | None  # 画面图文整帧 OCR 的抽帧率；None = 不做
    has_speech: bool  # False = 只有配乐、没有人声（sources.toml 写 speech = false），转写应为空
    html_container: str | None  # 网页原件（.html）正文所在元素的 class；只对 .html 原件有意义

    @property
    def screen_path(self) -> Path:
        return SCREEN_DIR / f"{self.id}.jsonl"

    @property
    def screen_text_path(self) -> Path:
        return TEXT_DIR / f"{self.id}.screen.md"

    @property
    def hardsub_path(self) -> Path:
        return HARDSUB_DIR / f"{self.id}.jsonl"

    @property
    def hardsub_srt_path(self) -> Path:
        return SRT_DIR / f"{self.id}.hardsub.srt"

    @property
    def compare_path(self) -> Path:
        return COMPARE_DIR / f"{self.id}.md"

    @property
    def text_path(self) -> Path:
        return TEXT_DIR / f"{self.id}.md"

    @property
    def ocr_path(self) -> Path:
        return OCR_DIR / f"{self.id}.jsonl"

    @property
    def asr_path(self) -> Path:
        return ASR_DIR / f"{self.id}.jsonl"

    @property
    def srt_path(self) -> Path:
        return SRT_DIR / f"{self.id}.srt"

    @property
    def has_text(self) -> bool:
        """这个状态下应当有 corpus/text/<id>.md。"""
        return self.status in (Status.EXTRACTED, Status.OCRED, Status.TRANSCRIBED)


# 登记表里允许出现、但流水线不使用的描述性字段；写错字段名要在加载时报出来，而不是静默忽略。
_DESCRIPTIVE_KEYS = {
    "authors", "publisher", "published", "isbn", "url", "notes", "original_title",
}
_REQUIRED_KEYS = {"id", "title", "kind", "perspective", "path", "sha256", "status"}
_OPTIONAL_KEYS = {"duplicate_of", "clean", "hardsub", "onscreen", "speech", "html"}


def load_sources(manifest: Path = MANIFEST) -> list[Source]:
    with manifest.open("rb") as f:
        entries = tomllib.load(f).get("source", [])
    if not entries:
        raise ValueError(f"{manifest} 里没有任何 [[source]]")

    sources = [_parse_source(e) for e in entries]

    ids = [s.id for s in sources]
    dupes = [i for i, n in Counter(ids).items() if n > 1]
    if dupes:
        raise ValueError(f"id 重复：{dupes}")
    by_id = {s.id: s for s in sources}
    for s in sources:
        if (s.status is Status.DUPLICATE) != (s.duplicate_of is not None):
            raise ValueError(f"{s.id}: status=duplicate 与 duplicate_of 必须同时出现")
        if s.duplicate_of is not None:
            target = by_id.get(s.duplicate_of)
            if target is None or target.status is Status.DUPLICATE:
                raise ValueError(f"{s.id}: duplicate_of 必须指向一个非 duplicate 的已登记条目")
        # 清洗规则只给「网页打印成的 PDF」用：pdftotext 会带出导航、广告、评论区。HTML 原件靠 [source.html] 取正文区，纯文本原件本身就是正文。
        needs_clean = s.kind is Kind.ARTICLE and s.status is Status.EXTRACTED and s.path.suffix == ".pdf"
        if (s.clean is not None) != needs_clean:
            raise ValueError(f"{s.id}: 只有已抽取、原件是 PDF 的网页文章需要且必须有 [source.clean]")
        if s.hardsub_band is not None and s.kind is not Kind.VIDEO:
            raise ValueError(f"{s.id}: 只有视频能配 [source.hardsub]")
        if s.onscreen_fps is not None and s.kind is not Kind.VIDEO:
            raise ValueError(f"{s.id}: 只有视频能配 [source.onscreen]")
        if not s.has_speech and s.kind is not Kind.VIDEO:
            raise ValueError(f"{s.id}: 只有视频能写 speech = false")
    return sources


def _parse_source(e: dict) -> Source:
    keys = set(e)
    sid = e.get("id", "<缺 id>")
    missing = _REQUIRED_KEYS - keys
    unknown = keys - _REQUIRED_KEYS - _OPTIONAL_KEYS - _DESCRIPTIVE_KEYS
    if missing or unknown:
        raise ValueError(f"{sid}: 缺字段 {sorted(missing)}，未知字段 {sorted(unknown)}")
    if not ID_PATTERN.fullmatch(sid):
        raise ValueError(f"{sid}: id 只允许小写字母、数字和连字符")
    if not re.fullmatch(r"[0-9a-f]{64}", e["sha256"]):
        raise ValueError(f"{sid}: sha256 格式不对")

    clean = None
    if "clean" in e:
        c = e["clean"]
        clean = CleanRules(
            body_start=re.compile(c["body_start"]),
            body_end=re.compile(c["body_end"]),
            drop_blocks=tuple((re.compile(a), re.compile(b)) for a, b in c["drop_blocks"]),
            drop_lines=tuple(re.compile(p) for p in c["drop_lines"]),
        )
    band = None
    if "hardsub" in e:
        lo, hi = e["hardsub"]["band"]
        if not 0 <= lo < hi <= 1:
            raise ValueError(f"{sid}: hardsub.band 要满足 0 ≤ 下沿 < 上沿 ≤ 1")
        band = (float(lo), float(hi))
    html_container = e["html"]["container"] if "html" in e else None
    is_html = e["path"].endswith(".html")
    if is_html != (html_container is not None):
        raise ValueError(f"{sid}: .html 原件必须写 [source.html] container，其他原件不能写")
    has_speech = e.get("speech", True)
    if not isinstance(has_speech, bool):
        raise ValueError(f"{sid}: speech 只能是 true / false")
    onscreen_fps = None
    if "onscreen" in e:
        onscreen_fps = int(e["onscreen"]["fps"])
        if onscreen_fps <= 0:
            raise ValueError(f"{sid}: onscreen.fps 必须为正整数")
    return Source(
        id=sid,
        title=e["title"],
        kind=Kind(e["kind"]),
        perspective=Perspective(e["perspective"]),
        path=ROOT / e["path"],
        sha256=e["sha256"],
        status=Status(e["status"]),
        duplicate_of=e.get("duplicate_of"),
        clean=clean,
        hardsub_band=band,
        onscreen_fps=onscreen_fps,
        has_speech=has_speech,
        html_container=html_container,
    )


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------- PDF → 页 → 行

def pdftotext_version() -> str:
    out = subprocess.run(["pdftotext", "-v"], capture_output=True, text=True, check=True)
    first = (out.stderr or out.stdout).splitlines()[0]
    return first.removeprefix("pdftotext version ").strip()


def pdf_pages(pdf: Path) -> list[list[str]]:
    """返回每页的非空行（已去首尾空白）。空页保留为空列表，保证页号与 PDF 一致。"""
    out = subprocess.run(
        ["pdftotext", "-enc", "UTF-8", str(pdf), "-"],
        capture_output=True, text=True, check=True,
    ).stdout
    pages = out.split("\f")
    # pdftotext 在最后一页之后也输出 \f，切出来的末尾空串不是一页。
    if pages and pages[-1].strip() == "":
        pages.pop()
    return [[ln.strip() for ln in p.splitlines() if ln.strip()] for p in pages]


def drop_page_numbers(pages: list[list[str]]) -> list[list[str]]:
    """去掉页末单独成行的页码（小米创业思考这类 PDF 有）。只看末行，正文里的数字行不动。"""
    return [p[:-1] if p and re.fullmatch(r"\d{1,4}", p[-1]) else p for p in pages]


@dataclasses.dataclass
class CleanReport:
    """每条规则命中次数。命中 0 的规则说明原文或 pdftotext 输出变了，测试会拦下。"""

    body_found: bool = False
    block_hits: list[int] = dataclasses.field(default_factory=list)
    line_hits: list[int] = dataclasses.field(default_factory=list)


def clean_article(pages: list[list[str]], rules: CleanRules) -> tuple[list[list[str]], CleanReport]:
    flat = [(pno, ln) for pno, page in enumerate(pages) for ln in page]
    report = CleanReport()

    start = next((i for i, (_, ln) in enumerate(flat) if rules.body_start.search(ln)), None)
    end = None
    if start is not None:
        end = next((i for i in range(start, len(flat)) if rules.body_end.search(flat[i][1])), None)
    if start is None or end is None:
        raise ValueError(f"正文起止标记没找到：start={start} end={end}")
    report.body_found = True
    flat = flat[start:end + 1]

    for open_re, close_re in rules.drop_blocks:
        hits, kept, i = 0, [], 0
        while i < len(flat):
            if open_re.search(flat[i][1]):
                j = next((k for k in range(i + 1, len(flat)) if close_re.search(flat[k][1])), None)
                if j is None:
                    raise ValueError(f"drop_block 只找到开头没找到结尾：{open_re.pattern}")
                hits += 1
                i = j + 1
                continue
            kept.append(flat[i])
            i += 1
        flat = kept
        report.block_hits.append(hits)

    for pat in rules.drop_lines:
        before = len(flat)
        flat = [(p, ln) for p, ln in flat if not pat.search(ln)]
        report.line_hits.append(before - len(flat))

    out: list[list[str]] = [[] for _ in pages]
    for pno, ln in flat:
        out[pno].append(ln)
    return out, report


# ---------------------------------------------------------------- 段落重排

def visual_width(s: str) -> int:
    # 中文排版里引号、破折号等 Ambiguous 字符也占全角，按 2 计。
    return sum(2 if unicodedata.east_asian_width(c) in "WFA" else 1 for c in s)


def full_line_width(pages: list[list[str]]) -> int:
    """整份文档里出现最多的行宽，即排版行宽。比它窄 4 个半角（2 个汉字）以上的行视为段末。"""
    widths = Counter(visual_width(ln) for p in pages for ln in p)
    if not widths:
        raise ValueError("文档没有任何文本行")
    return widths.most_common(1)[0][0]


def _join(a: str, b: str) -> str:
    # 中文折行处不加空格；英文按词折行，两侧都是字母时补一个空格。数字不补（「36\n0」原本是「360」）。
    if a and b and a[-1].isascii() and a[-1].isalpha() and b[0].isascii() and b[0].isalpha():
        return a + " " + b
    return a + b


# 「快满」的范围：比满行窄 12 个半角（6 个汉字）以内。
NEAR_FULL_SLACK = 12
# 可以作段尾的行尾字符。冒号算：「雷军说：」后面常另起一段引语。
SENTENCE_END = set("。！？…”’）」』：；.!?:;)")


def _line_end(ln: str) -> str:
    """行尾最后一个可见字符。网页打印的 PDF 行尾常带图标字体的私用区字符（U+E91A 等），一并去掉。"""
    t = ln.rstrip()
    while t and (t[-1].isspace() or unicodedata.category(t[-1]) == "Co"):
        t = t[:-1]
    return t[-1:]


def reflow(pages: list[list[str]]) -> str:
    """把按版面折行的文字还原成段落，每页开头插入页码锚点。

    段落跨页时锚点嵌在段落中间，段落本身不被切断。
    判据是行宽：满宽的行继续下一行，窄行结束段落。满宽行恰好是段末时会和下一段粘在一起，
    这是已知误差，换成按句末标点判断会把大量跨行句子切断，更糟。
    句末标点只用来否决：比满行窄、但窄得不多（NEAR_FULL_SLACK 以内）且行尾不是句末标点的行，仍接下一行。
    两端对齐排版的满行字数随标点挤压浮动 2–3 个字（《一往无前》满行 29–32 字），
    行尾放不下的英文词、数字串整个挪到下一行也会让上一行变短（「被称作 / MIUI。」）。
    下一行若是不带句末标点的窄行（小标题），不否决：张宏涛那本的「……采访时如是说 / 背景介绍」、
    华为讲话里没说完的句子后紧跟小标题，都是真分段。
    """
    full = full_line_width(pages)
    threshold = full - 4
    flat = [(pno, ln) for pno, page in enumerate(pages, start=1) for ln in page]

    def ends_paragraph(i: int) -> bool:
        ln = flat[i][1]
        w = visual_width(ln)
        if w >= threshold:
            return False
        if w < full - NEAR_FULL_SLACK or _line_end(ln) in SENTENCE_END:
            return True
        nxt = flat[i + 1][1] if i + 1 < len(flat) else ""
        return visual_width(nxt) < threshold and _line_end(nxt) not in SENTENCE_END

    paragraphs: list[str] = []
    buf = ""
    i = 0
    for pno, page in enumerate(pages, start=1):
        marker = PAGE_MARKER.format(pno)
        if buf:
            buf += marker
        else:
            paragraphs.append(marker)
        for ln in page:
            buf = _join(buf, ln) if buf and not buf.endswith("-->") else buf + ln
            if ends_paragraph(i):
                paragraphs.append(buf)
                buf = ""
            i += 1
    if buf:
        paragraphs.append(buf)
    return "\n\n".join(paragraphs) + "\n"


# ---------------------------------------------------------------- 生成物

def _document(source: Source, extra: dict, command: str, body: str) -> str:
    front = {
        "id": source.id,
        "title": source.title,
        "kind": source.kind.value,
        "perspective": source.perspective.value,
        "source_sha256": source.sha256,
        **extra,
    }
    head = "\n".join(f"{k}: {json.dumps(v, ensure_ascii=False)}" for k, v in front.items())
    note = f"<!-- 生成物，勿手改。重新生成：python3 scripts/corpus.py {command} --id {source.id} -->"
    return f"---\n{head}\n---\n\n{note}\n\n{body}"


def render(source: Source, pages: list[list[str]], tool_version: str) -> str:
    extra = {"pages": len(pages), "generator": f"scripts/corpus.py extract（pdftotext {tool_version}）"}
    return _document(source, extra, "extract", reflow(pages))


# ---------------------------------------------------------------- 网页 / 纯文本原件 → 段落

# 网页、纯文本没有分页：整篇记为第 1 页，开头放 <!-- p.1 --> 锚点，引用方式与 PDF 文章一致（id + p.1）。

_HTML_BLOCKS = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote"}
_HTML_VOID = {"br", "img", "hr", "meta", "link", "input", "wbr"}


class _ContainerText(html.parser.HTMLParser):
    """收集 class 含指定名字的第一个元素里的文字；块级标签处断段。"""

    def __init__(self, container: str):
        super().__init__(convert_charrefs=True)
        self.container = container
        self.depth = 0  # >0 表示在容器内；容器之后的同名元素不再收
        self.done = False
        self.buf: list[str] = []
        self.paragraphs: list[str] = []

    def _flush(self) -> None:
        text = re.sub(r"\s+", " ", "".join(self.buf)).strip()
        if text:
            self.paragraphs.append(text)
        self.buf = []

    def handle_starttag(self, tag, attrs):
        if self.depth:
            if tag in _HTML_BLOCKS:
                self._flush()
            if tag not in _HTML_VOID:
                self.depth += 1
        elif not self.done and self.container in (dict(attrs).get("class") or "").split():
            self.depth = 1

    def handle_endtag(self, tag):
        if not self.depth or tag in _HTML_VOID:
            return
        if tag in _HTML_BLOCKS:
            self._flush()
        self.depth -= 1
        if self.depth == 0:
            self._flush()
            self.done = True

    def handle_data(self, data):
        if self.depth:
            self.buf.append(data)


def html_paragraphs(page: str, container: str) -> list[str]:
    """网页原件 → 正文段落。只取 class 含 container 的元素（如爱思想的 article-content），站点导航、评论、版权声明都在它外面。"""
    p = _ContainerText(container)
    p.feed(page)
    p.close()
    if not p.done or not p.paragraphs:
        raise ValueError(f"网页里没找到 class 含 {container!r} 的正文区，或正文为空")
    return p.paragraphs


def text_paragraphs(text: str) -> list[str]:
    """纯文本原件 → 段落：一行一段，去掉首尾空白（含全角缩进「　　」），丢掉空行。"""
    paras = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if not paras:
        raise ValueError("纯文本原件是空的")
    return paras


def markdown_body(text: str) -> str:
    """Markdown 原件 → 正文：原样保留（表格、标题层级都要留着），只统一换行符、去掉首尾空白。

    不按 text_paragraphs 一行一段处理：那样表格每行之间会插空行，表格就散了。
    """
    body = text.replace("\r\n", "\n").strip()
    if not body:
        raise ValueError("Markdown 原件是空的")
    return body


def render_single_page(source: Source, paragraphs: list[str], what: str) -> str:
    extra = {"pages": 1, "generator": f"scripts/corpus.py extract（{what}）"}
    return _document(source, extra, "extract", PAGE_MARKER.format(1) + "\n\n" + "\n\n".join(paragraphs) + "\n")


def parse_front_matter(text: str) -> dict:
    m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    if not m:
        raise ValueError("缺 front matter")
    out = {}
    for line in m.group(1).splitlines():
        key, _, raw = line.partition(": ")
        out[key] = json.loads(raw)
    return out


def extract_text(source: Source) -> tuple[str, CleanReport | None]:
    """从原始文件生成 Markdown 文本（不落盘）。"""
    if source.status is not Status.EXTRACTED:
        raise ValueError(f"{source.id}: status={source.status.value}，不走文本抽取")
    actual = sha256_of(source.path)
    if actual != source.sha256:
        raise ValueError(f"{source.id}: 原始文件 sha256 不符（登记 {source.sha256}，实际 {actual}）")
    suffix = source.path.suffix
    if suffix == ".pdf":
        pages = drop_page_numbers(pdf_pages(source.path))
        report = None
        if source.clean is not None:
            pages, report = clean_article(pages, source.clean)
        return render(source, pages, pdftotext_version()), report
    if suffix == ".html":
        paras = html_paragraphs(source.path.read_text(encoding="utf-8"), source.html_container)
        return render_single_page(source, paras, f"网页正文区 .{source.html_container}"), None
    if suffix == ".txt":
        return render_single_page(source, text_paragraphs(source.path.read_text(encoding="utf-8")), "纯文本"), None
    if suffix == ".md":
        return render_single_page(source, [markdown_body(source.path.read_text(encoding="utf-8"))], "Markdown 原文"), None
    raise ValueError(f"{source.id}: 不认识的原件格式 {suffix}")


def write_text_file(source: Source) -> Path:
    text, report = extract_text(source)
    if report is not None and (0 in report.block_hits or 0 in report.line_hits):
        raise ValueError(f"{source.id}: 有清洗规则命中 0 次 {report}，先核对 sources.toml")
    TEXT_DIR.mkdir(parents=True, exist_ok=True)
    source.text_path.write_text(text, encoding="utf-8")
    return source.text_path


# ---------------------------------------------------------------- OCR jsonl → 段落

# 页眉页脚的位置阈值按《创业没有时间表》实测：页眉 y0/H 在 0.073–0.084，页码 y0/H 在 0.915–0.939，
# 正文在 0.12–0.88 之间。封面书名也在顶部，靠行高区分：页眉行高约 0.017H，封面大字 0.1H 以上。
# 不用「本页行高中位数」作参照——封面大字多，中位数本身被拉高，书名会被当成页眉删掉。
_HEADER_MAX_Y = 0.095
_HEADER_MAX_HEIGHT = 0.03
_FOOTER_MIN_Y = 0.905


def read_jsonl(path: Path) -> tuple[dict, list[dict]]:
    with path.open(encoding="utf-8") as f:
        rows = [json.loads(ln) for ln in f if ln.strip()]
    if not rows:
        raise ValueError(f"{path} 是空文件")
    return rows[0], rows[1:]


def _merge_rows(lines: list[list]) -> list[list]:
    """OCR 有时把同一行切成几个框（目录的序号和标题），按纵向重叠合并成一行。"""
    rows: list[list] = []
    for ln in sorted(lines, key=lambda b: (b[1], b[0])):
        x0, y0, x1, y1, text, _ = ln
        if rows:
            r = rows[-1]
            h = min(y1 - y0, r[3] - r[1])
            if abs(y0 - r[1]) < 0.5 * h:
                gap = " " if x0 - r[2] > h else ""
                rows[-1] = [r[0], min(r[1], y0), x1, max(r[3], y1), r[4] + gap + text]
                continue
        rows.append([x0, y0, x1, y1, text])
    return rows


def ocr_page_lines(page: dict, strip_running: bool, right_quantile: float = 1.0) -> list[str]:
    """一页 OCR 结果 → 段落列表（段内已拼接）。

    分段判据：行首缩进（比左边界多 ≥1 个字高）、上方空白大于 1.5 个字高、上一行没写满（右侧空出 ≥1.5 个字高）。
    """
    H = page["height"]
    lines = page["lines"]
    if strip_running:
        lines = [
            b for b in lines
            if not (b[1] / H < _HEADER_MAX_Y and (b[3] - b[1]) / H < _HEADER_MAX_HEIGHT)
            and not (b[1] / H > _FOOTER_MIN_Y and re.fullmatch(r"\d{1,4}", b[4].strip()))
        ]
    rows = _merge_rows(lines)
    if not rows:
        return []
    heights = sorted(r[3] - r[1] for r in rows)
    # 取下中位数：行数少时（封面、截图）大字会把上中位数拉成大字的高度，分段阈值随之失灵。
    h = heights[(len(heights) - 1) // 2]
    left = min(r[0] for r in rows)
    # 右边界按 right_quantile 分位取。书页是排版整齐的文字块，取最大值（1.0）；
    # 截图里状态栏、按钮常比正文更靠右，取最大值会让每行正文都显得「没写满」而断段，所以截图用 0.8。
    # 书页不能也用 0.8：版权页、参考文献这类短行多的页面，分位数偏小，会把各行误拼成一段（实测 20 处）。
    rights = sorted(r[2] for r in rows)
    right = rights[min(len(rights) - 1, int(len(rights) * right_quantile))]

    paras: list[str] = []
    buf = ""
    prev = None
    for r in rows:
        new_para = prev is None or (
            r[0] - left >= h
            or r[1] - prev[3] > 1.5 * h
            or right - prev[2] >= 1.5 * h
        )
        if new_para and buf:
            paras.append(buf)
            buf = ""
        buf = _join(buf, r[4]) if buf else r[4]
        prev = r
    if buf:
        paras.append(buf)
    return paras


# 放大那一遍的框要比原尺寸那一遍高出这么多分，才替换掉与它重叠的原框（分数相近时保留原尺寸的切分）。
UPSCALE_REPLACE_MARGIN = 0.02


def merge_upscaled(page: dict) -> list[list]:
    """合并原尺寸与放大识别的两遍结果。

    放大那一遍的每个框：
    - 与原尺寸的框都不重叠、且至少 2 个字 → 补进来（原尺寸漏认的小字）；单字多是边框、线条被误认（实测补进一个「一」把句子断开）；
    - 与若干原框重叠（交集占较小框面积一半以上）→ 分数比它们都高出 UPSCALE_REPLACE_MARGIN、且字数不少于它们之和，
      才整体替换。字数条件来自实测：放大后常见分数略高却丢字（「99元」→「99」、「澎湃P1」→「澎湃1」）。
    """
    base = [list(b) for b in page["lines"]]
    extra = next((v for k, v in page.items() if k.startswith("lines_x")), None)
    if not extra:
        return base

    def overlaps(a, b) -> bool:
        ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
        iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
        small = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1])) or 1
        return ix * iy / small >= 0.5

    for b in extra:
        hit = [i for i, a in enumerate(base) if overlaps(a, b)]
        if not hit:
            if len(_plain(b[4])) >= 2:
                base.append(list(b))
        elif (b[5] > max(base[i][5] for i in hit) + UPSCALE_REPLACE_MARGIN
              and len(_plain(b[4])) >= sum(len(_plain(base[i][4])) for i in hit)):
            base = [a for i, a in enumerate(base) if i not in hit] + [list(b)]
    return base


def render_ocr(source: Source, meta: dict, pages: list[dict]) -> str:
    is_book = source.kind is Kind.BOOK
    chunks: list[str] = []
    for page in pages:
        chunks.append(PAGE_MARKER.format(page["page"]))
        merged = {**page, "lines": merge_upscaled(page)}
        chunks.extend(ocr_page_lines(merged, strip_running=is_book, right_quantile=1.0 if is_book else 0.8))
    scores = [b[5] for p in pages for b in merge_upscaled(p)]
    extra = {
        "pages": len(pages),
        # 置信度 < 0.9 的识别行占比，供判断这份 OCR 能信几分；逐行分数在 corpus/ocr/<id>.jsonl。
        "ocr_low_confidence_ratio": round(sum(s < 0.9 for s in scores) / len(scores), 4) if scores else 0,
        "generator": f"scripts/corpus.py build（{meta['engine']}）",
    }
    return _document(source, extra, "build", "\n\n".join(chunks) + "\n")


# ---------------------------------------------------------------- ASR jsonl → 文本与字幕

# Whisper 中文输出常混用半角标点；只替换紧跟在汉字后面的半角标点，英文和数字里的逗号句点不动。
_HALF_TO_FULL = {",": "，", "?": "？", "!": "！", ":": "：", ";": "；"}
_CJK_PUNCT = re.compile(r"(?<=[\u4e00-\u9fff])([,?!:;])")

# 低置信判据：段的 avg_logprob 低于 -1，或段内逐字概率的平均值低于 0.7。
# 不看 no_speech_prob：large-v3 上它普遍偏高（央财专访 800 段里 707 段 > 0.6，avg_logprob 却都在 -0.1 附近、文字正确），
# faster-whisper 自己也只在它与 avg_logprob < -1 同时成立时才判为无语音。
# 0.7 来自实测：央财专访 4 / 800 段、纪录片 27 / 585 段低于它，抽看都是听错的（「全策全力」「这个高仿位」）。
LOW_CONF_LOGPROB = -1.0
LOW_CONF_WORD_PROB = 0.7


def normalize_asr_text(text: str) -> str:
    return _CJK_PUNCT.sub(lambda m: _HALF_TO_FULL[m.group(1)], text.strip())


def _is_low_conf(seg: dict) -> bool:
    probs = [w[3] for w in seg.get("words") or []]
    return seg["avg_logprob"] < LOW_CONF_LOGPROB or (bool(probs) and sum(probs) / len(probs) < LOW_CONF_WORD_PROB)


def _ts(sec: float, srt: bool) -> str:
    ms = round(sec * 1000)
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}" if srt else f"{h:02d}:{m:02d}:{s:02d}"


def render_srt(segments: list[dict]) -> str:
    blocks = [
        f"{i}\n{_ts(seg['start'], True)} --> {_ts(seg['end'], True)}\n{normalize_asr_text(seg['text'])}\n"
        for i, seg in enumerate(segments, start=1)
    ]
    return "\n".join(blocks)


def render_asr(source: Source, meta: dict, segments: list[dict]) -> str:
    lines = []
    for seg in segments:
        flag = " <!-- 低置信 -->" if _is_low_conf(seg) else ""
        lines.append(f"[{_ts(seg['start'], False)}] {normalize_asr_text(seg['text'])}{flag}")
    extra = {
        "duration": meta["duration"],
        "segments": len(segments),
        "asr_low_confidence_segments": sum(_is_low_conf(s) for s in segments),
        "generator": f"scripts/corpus.py build（{meta['engine']}，{meta['model']}@{meta['model_revision'][:7]}）",
    }
    note = "<!-- 自动语音识别结果，人名、术语可能听错；时间戳对应原视频。 -->"
    return _document(source, extra, "build", note + "\n\n" + "\n\n".join(lines) + "\n")


# ---------------------------------------------------------------- 画面字幕 jsonl → 字幕条 → 与转写对照

# 置信度阈值：对白字幕识别分数几乎都 ≥ 0.95，台标、水印、花字多在 0.5–0.8（CCTV2「遇见大咖」台标实测 0.56–0.78）。
HARDSUB_MIN_SCORE = 0.8
# 同一文字出现在超过这个比例的抽样帧里，视为常驻文字（台标、人名条、节目名），不是对白。
HARDSUB_STATIC_RATIO = 0.2
# 相邻帧文字相似度达到这个值视为同一条字幕（同一条字幕在不同帧上会有一两个字的识别差异）。
HARDSUB_SAME_CUE = 0.75

_PUNCT_OR_SPACE = re.compile(r"[\s\W_]+")


def _plain(text: str) -> str:
    """比对用的文本：去掉标点、空白，只留文字和数字。"""
    return _PUNCT_OR_SPACE.sub("", text)


def _similar(a: str, b: str) -> float:
    if not a and not b:
        return 1.0
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()


def hardsub_cues(meta: dict, frames: list[dict]) -> list[dict]:
    """逐帧识别结果 → 字幕条 [{start, end, text}]。

    frames 只含识别到文字的帧；两帧时间差超过 1.5 个抽帧间隔就算中间断开。
    一条字幕的文字取它覆盖的各帧里出现次数最多的写法（同票取先出现的）。
    """
    step = 1 / meta["fps"]
    per_frame = []
    for fr in frames:
        kept = [b for b in fr["lines"] if b[5] >= HARDSUB_MIN_SCORE]
        per_frame.append((fr["t"], [b[4].strip() for b in sorted(kept, key=lambda b: (b[1], b[0]))]))
    sampled = max(1, round(meta["duration"] * meta["fps"]))
    counts = Counter(t for _, texts in per_frame for t in set(texts))
    static = {t for t, n in counts.items() if n / sampled > HARDSUB_STATIC_RATIO}

    cues: list[dict] = []
    for t, texts in per_frame:
        text = "".join(x for x in texts if x not in static)
        if not _plain(text):
            continue
        cur = cues[-1] if cues else None
        if cur and t - cur["last"] <= 1.5 * step and _similar(_plain(text), _plain(cur["variants"][-1])) >= HARDSUB_SAME_CUE:
            cur["variants"].append(text)
            cur["last"] = t
        else:
            cues.append({"start": t, "last": t, "variants": [text]})
    return [
        {"start": c["start"], "end": round(c["last"] + step, 2),
         "text": Counter(c["variants"]).most_common(1)[0][0]}
        for c in cues
    ]


def compare_rows(segments: list[dict], cues: list[dict]) -> list[dict]:
    """按画面字幕逐条对照：每条字幕配上同一时段内的转写文字（按字级时间戳归属）。

    每个字归给时间上离它中点最近的那条字幕（落在字幕起止之内距离为 0）；
    画面字幕起止只精确到抽帧间隔 0.5 秒，所以距离 0.25 秒以内仍算数，再远的字不归任何一条。
    不用「各自放宽窗口、先到先得」：相邻两条放宽后会重叠，后一条开头的字会被前一条抢走。
    """
    picked: list[list[str]] = [[] for _ in cues]
    for seg in segments:
        for ws, we, text, _ in seg["words"]:
            mid = (ws + we) / 2
            best, best_d = None, 0.25
            for i, c in enumerate(cues):
                d = max(c["start"] - mid, mid - c["end"], 0.0)
                if d < best_d or (d == 0.0 and best_d == 0.0 and best is None):
                    best, best_d = i, d
            if best is not None:
                picked[best].append(text)
    rows = []
    for c, words in zip(cues, picked):
        asr = normalize_asr_text("".join(words))
        rows.append({
            "start": c["start"], "hardsub": c["text"], "asr": asr,
            "similarity": round(_similar(_plain(c["text"]), _plain(asr)), 2),
        })
    return rows


def render_compare(source: Source, asr_meta: dict, segments: list[dict], hs_meta: dict, cues: list[dict]) -> str:
    rows = compare_rows(segments, cues)
    asr_all = _plain("".join(s["text"] for s in segments))
    sub_all = _plain("".join(c["text"] for c in cues))
    extra = {
        "duration": asr_meta["duration"],
        "hardsub_cues": len(cues),
        # 全片层面的字符相似度（0–1）：两边都去掉标点后整体比对。
        "overall_similarity": round(_similar(asr_all, sub_all), 3),
        "generator": f"scripts/corpus.py build（转写 {asr_meta['model']}，字幕 {hs_meta['engine']}）",
    }

    def cell(text: str) -> str:
        return text.replace("|", "\\|") or "—"

    lines = [
        "<!-- 画面字幕是出品方压在视频里的字，多数比语音识别准，但只覆盖有字幕的片段；"
        "一致度是去掉标点后的字符相似度，低于 0.6 的行标 ⚠，值得回原视频核对。"
        "画面字幕区里偶尔混进人名条、花字，也会表现为一致度低。 -->",
        "",
        "| 时间 | 画面字幕 | 同时段语音转写 | 一致度 |",
        "|---|---|---|---|",
    ]
    for r in rows:
        sim = f"{r['similarity']:.2f}" + (" ⚠" if r["similarity"] < 0.6 else "")
        lines.append(f"| {_ts(r['start'], False)} | {cell(r['hardsub'])} | {cell(r['asr'])} | {sim} |")
    return _document(source, extra, "build", "\n".join(lines) + "\n")


# ---------------------------------------------------------------- 画面图文 jsonl → 分屏

# 相邻两帧文字行集合的重合度（交集 / 并集）达到这个值，算同一屏（图文逐行出现时会多几行或少几行）。
# 不用「交集 / 较小集合」：转场时 A → A+B → B，那样会把 A 屏和 B 屏串成一屏，B 的内容被丢掉。
SCREEN_SAME = 0.5


# 常驻文字（台标、水印）按「写法相近 + 位置相近」归成一类再计帧数：B 站水印带动画，逐帧识别成
# 「鹤林文bil」「鹤林文l」「biibili」「Mbili」等残缺写法，按原文精确计数时每种都不到 20%，会漏过。
# 0.5 与 0.1 来自实测：残缺写法与完整写法的相似度在 0.55–0.86，水印中心点逐帧漂移不超过画面的 0.1。
# 与类里任一成员相近即归入（「鹤林文bilibili」与「鹤林文」只有 0.43，但与「鹤林文bil」有 0.71）；位置条件挡住画面别处的文字。
SCREEN_STATIC_SIMILAR = 0.5
SCREEN_STATIC_NEAR = 0.1


def static_screen_clusters(meta: dict, frames: list[dict]) -> list[dict]:
    """常驻文字的各类 [{text, ratio, members}]：text 是出现帧数最多的写法，ratio 是该类出现的帧数占抽样帧的比例。"""
    sampled = max(1, round(meta["duration"] * meta["fps"]))
    seen: dict[str, set[int]] = {}
    pos: dict[str, list[tuple[float, float]]] = {}
    original: dict[str, Counter] = {}
    for i, fr in enumerate(frames):
        for b in fr["lines"]:
            p = _plain(b[4])
            if not p:
                continue
            seen.setdefault(p, set()).add(i)
            original.setdefault(p, Counter())[b[4].strip()] += 1
            pos.setdefault(p, []).append(((b[0] + b[2]) / 2 / fr["width"], (b[1] + b[3]) / 2 / fr["height"]))
    clusters: list[dict] = []
    for p in sorted(seen, key=lambda t: (-len(seen[t]), t)):
        cx = sum(x for x, _ in pos[p]) / len(pos[p])
        cy = sum(y for _, y in pos[p]) / len(pos[p])
        for c in clusters:
            if (abs(cx - c["x"]) <= SCREEN_STATIC_NEAR and abs(cy - c["y"]) <= SCREEN_STATIC_NEAR
                    and any(_similar(p, m) >= SCREEN_STATIC_SIMILAR for m in c["members"])):
                c["members"].append(p)
                c["frames"] |= seen[p]
                break
        else:
            clusters.append({"x": cx, "y": cy, "members": [p], "frames": set(seen[p])})
    return [{"text": original[c["members"][0]].most_common(1)[0][0], "ratio": round(len(c["frames"]) / sampled, 2), "members": c["members"]}
            for c in clusters if len(c["frames"]) / sampled > HARDSUB_STATIC_RATIO]


def _screen_lines(frame: dict, exclude: tuple[float, float] | None, static: set[str]) -> list[list]:
    H = frame["height"]
    out = []
    for b in frame["lines"]:
        p = _plain(b[4])
        # 只有 1 个字的多是飞入动画的残帧、图标被误认（「米」「MI」的一半），不收。
        if b[5] < HARDSUB_MIN_SCORE or len(p) < 2 or p in static:
            continue
        mid = (b[1] + b[3]) / 2 / H
        if exclude and exclude[0] <= mid <= exclude[1]:
            continue  # 对白字幕区，已由 hardsub 那层负责
        out.append(b)
    return out


def screens(meta: dict, frames: list[dict], exclude: tuple[float, float] | None) -> list[dict]:
    """逐帧整帧识别结果 → 一屏一条 [{start, end, frame}]，frame 是该屏文字最多的那一帧（已过滤）。

    常驻文字（台标、水印、一直挂着的标题条）见 static_screen_clusters；对白字幕区按 exclude 排除。
    只出现一帧、文字又被前后某一屏包含的，是花字飞入飞出的中间帧，丢掉。
    """
    step = 1 / meta["fps"]
    static = {m for c in static_screen_clusters(meta, frames) for m in c["members"]}

    groups: list[dict] = []
    for fr in frames:
        kept = _screen_lines(fr, exclude, static)
        if not kept:
            continue
        keys = {_plain(b[4]) for b in kept}
        chars = sum(len(k) for k in keys)
        g = groups[-1] if groups else None
        if g and fr["t"] - g["last"] <= 1.5 * step:
            overlap = len(keys & g["keys"]) / len(keys | g["keys"])
            if overlap >= SCREEN_SAME:
                g["last"] = fr["t"]
                g["keys"] = keys
                if chars > g["chars"]:
                    g["best"], g["chars"] = {**fr, "lines": kept}, chars
                continue
        groups.append({"start": fr["t"], "last": fr["t"], "keys": keys, "best": {**fr, "lines": kept}, "chars": chars})

    def joined(g: dict) -> str:
        return "".join(_plain(b[4]) for b in g["best"]["lines"])

    out = []
    for i, g in enumerate(groups):
        if g["start"] == g["last"]:
            neighbours = [joined(groups[j]) for j in (i - 1, i + 1) if 0 <= j < len(groups)]
            if all(any(_plain(b[4]) in n for n in neighbours) for b in g["best"]["lines"]):
                continue
        out.append({"start": g["start"], "end": round(g["last"] + step, 2), "frame": g["best"]})
    return out


def render_screens(source: Source, meta: dict, frames: list[dict]) -> str:
    shots = screens(meta, frames, source.hardsub_band)
    static = [c for c in static_screen_clusters(meta, frames) if len(_plain(c["text"])) >= 2]
    parts = ["<!-- 画面上的图文（字幕区除外），每秒抽 1 帧整帧 OCR，连续相同的画面合并为一屏，取文字最全的一帧。"
             "画面里的实拍招牌、产品屏幕文字也会被识别进来。 -->"]
    if static:
        # 台标、水印、一直挂着的标题条：每类只列一次（取出现最多的写法），不在逐屏内容里重复。
        parts.append("## 常驻文字")
        parts.append("\n".join(f"- {c['text']}（{round(c['ratio'] * 100)}% 的帧）"
                               for c in sorted(static, key=lambda c: -c["ratio"])))
        parts.append("## 逐屏")
    for sh in shots:
        parts.append(f"### [{_ts(sh['start'], False)}–{_ts(sh['end'], False)}]")
        page = {**sh["frame"], "page": 0}
        parts.extend(ocr_page_lines(page, strip_running=False, right_quantile=0.8))
    extra = {
        "duration": meta["duration"],
        "screens": len(shots),
        "static_texts": len(static),
        "generator": f"scripts/corpus.py build（{meta['engine']}，{meta['fps']} 帧/秒）",
    }
    return _document(source, extra, "build", "\n\n".join(parts) + "\n")


def build_outputs(source: Source) -> dict[Path, str]:
    """从 ocr/asr 的 jsonl 生成该条目的全部文本产物（不落盘）。"""
    if source.status is Status.OCRED:
        meta, pages = read_jsonl(source.ocr_path)
        _check_meta(source, meta)
        return {source.text_path: render_ocr(source, meta, pages)}
    if source.status is Status.TRANSCRIBED:
        meta, segs = read_jsonl(source.asr_path)
        _check_meta(source, meta)
        out = {source.text_path: render_asr(source, meta, segs), source.srt_path: render_srt(segs)}
        if source.hardsub_band is not None:
            hs_meta, frames = read_jsonl(source.hardsub_path)
            _check_meta(source, hs_meta)
            cues = hardsub_cues(hs_meta, frames)
            out[source.hardsub_srt_path] = render_srt(
                [{"start": c["start"], "end": c["end"], "text": c["text"]} for c in cues])
            out[source.compare_path] = render_compare(source, meta, segs, hs_meta, cues)
        if source.onscreen_fps is not None:
            sc_meta, frames = read_jsonl(source.screen_path)
            _check_meta(source, sc_meta)
            out[source.screen_text_path] = render_screens(source, sc_meta, frames)
        return out
    raise ValueError(f"{source.id}: status={source.status.value}，没有可 build 的中间结果")


def _check_meta(source: Source, meta: dict) -> None:
    if meta.get("id") != source.id or meta.get("source_sha256") != source.sha256:
        raise ValueError(f"{source.id}: 中间结果的 id/sha256 与登记不符，原始文件换过，要重跑识别")


# ---------------------------------------------------------------- 命令行

def cmd_status(sources: list[Source]) -> int:
    for s in sources:
        out = s.text_path
        size = f"{len(out.read_text(encoding='utf-8')):>8} 字符" if out.exists() else "       — "
        raw = "raw✓" if s.path.exists() else "raw✗"
        print(f"{s.status.value:<10} {s.kind.value:<8} {raw}  {size}  {s.id}")
    return 0


def cmd_verify(sources: list[Source]) -> int:
    bad = 0
    for s in sources:
        if not s.path.exists():
            print(f"缺失  {s.id}  {s.path.relative_to(ROOT)}")
            bad += 1
        elif sha256_of(s.path) != s.sha256:
            print(f"不符  {s.id}  {s.path.relative_to(ROOT)}")
            bad += 1
        else:
            print(f"一致  {s.id}")
    print(f"共 {len(sources)} 个，异常 {bad} 个")
    return 1 if bad else 0


def cmd_build(sources: list[Source], only: str | None) -> int:
    targets = [
        s for s in sources
        if s.status in (Status.OCRED, Status.TRANSCRIBED) and (only is None or s.id == only)
    ]
    if not targets:
        print(f"没有可 build 的条目（--id {only}）", file=sys.stderr)
        return 1
    for s in targets:
        for path, text in build_outputs(s).items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
            print(f"写入 {path.relative_to(ROOT)}")
    return 0


def cmd_extract(sources: list[Source], only: str | None) -> int:
    targets = [s for s in sources if s.status is Status.EXTRACTED and (only is None or s.id == only)]
    if not targets:
        print(f"没有可抽取的条目（--id {only}）", file=sys.stderr)
        return 1
    for s in targets:
        path = write_text_file(s)
        print(f"写入 {path.relative_to(ROOT)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    sub.add_parser("verify")
    for name in ("extract", "build"):
        sub.add_parser(name).add_argument("--id")
    args = ap.parse_args(argv)

    sources = load_sources()
    if args.cmd == "status":
        return cmd_status(sources)
    if args.cmd == "verify":
        return cmd_verify(sources)
    if args.cmd == "build":
        return cmd_build(sources, args.id)
    return cmd_extract(sources, args.id)


if __name__ == "__main__":
    sys.exit(main())
