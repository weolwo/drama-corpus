#!/usr/bin/env python3
"""语料流水线：sources.toml（登记）→ raw/（原始文件，本机）→ corpus/text/<id>.md（生成物）。

只用标准库；外部依赖只有 poppler 的 pdftotext。用法：

    python3 scripts/corpus.py status            # 各素材当前状态
    python3 scripts/corpus.py verify            # 按 sha256 核对 raw/ 下的原始文件
    python3 scripts/corpus.py extract [--id X]  # 重新生成 corpus/text/*.md

corpus/text/ 下的文件是生成物：要改内容就改规则（sources.toml 的 clean.*，或本文件的重排逻辑）
再重新生成，不要手改——tests 会用原始文件重新抽一遍逐字比对。
"""
from __future__ import annotations

import argparse
import dataclasses
import enum
import hashlib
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

ID_PATTERN = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
PAGE_MARKER = "<!-- p.{} -->"
PAGE_MARKER_PATTERN = re.compile(r"<!-- p\.(\d+) -->")


class Status(enum.Enum):
    EXTRACTED = "extracted"
    NEEDS_OCR = "needs_ocr"
    NEEDS_ASR = "needs_asr"
    DUPLICATE = "duplicate"


class Kind(enum.Enum):
    BOOK = "book"
    ARTICLE = "article"
    VIDEO = "video"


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

    @property
    def text_path(self) -> Path:
        return TEXT_DIR / f"{self.id}.md"


# 登记表里允许出现、但流水线不使用的描述性字段；写错字段名要在加载时报出来，而不是静默忽略。
_DESCRIPTIVE_KEYS = {
    "authors", "publisher", "published", "isbn", "url", "notes", "original_title",
}
_REQUIRED_KEYS = {"id", "title", "kind", "perspective", "path", "sha256", "status"}
_OPTIONAL_KEYS = {"duplicate_of", "clean"}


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
        if (s.clean is not None) != (s.kind is Kind.ARTICLE and s.status is Status.EXTRACTED):
            raise ValueError(f"{s.id}: 只有已抽取的网页文章需要且必须有 [source.clean]")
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


def reflow(pages: list[list[str]]) -> str:
    """把按版面折行的文字还原成段落，每页开头插入页码锚点。

    段落跨页时锚点嵌在段落中间，段落本身不被切断。
    判据是行宽：满宽的行继续下一行，窄行结束段落。满宽行恰好是段末时会和下一段粘在一起，
    这是已知误差，换成按句末标点判断会把大量跨行句子切断，更糟。
    """
    threshold = full_line_width(pages) - 4
    paragraphs: list[str] = []
    buf = ""
    for pno, page in enumerate(pages, start=1):
        marker = PAGE_MARKER.format(pno)
        if buf:
            buf += marker
        else:
            paragraphs.append(marker)
        for ln in page:
            buf = _join(buf, ln) if buf and not buf.endswith("-->") else buf + ln
            if visual_width(ln) < threshold:
                paragraphs.append(buf)
                buf = ""
    if buf:
        paragraphs.append(buf)
    return "\n\n".join(paragraphs) + "\n"


# ---------------------------------------------------------------- 生成物

def render(source: Source, pages: list[list[str]], tool_version: str) -> str:
    body = reflow(pages)
    front = {
        "id": source.id,
        "title": source.title,
        "kind": source.kind.value,
        "perspective": source.perspective.value,
        "source_sha256": source.sha256,
        "pages": len(pages),
        "generator": f"scripts/corpus.py extract（pdftotext {tool_version}）",
    }
    head = "\n".join(f"{k}: {json.dumps(v, ensure_ascii=False)}" for k, v in front.items())
    note = f"<!-- 生成物，勿手改。重新生成：python3 scripts/corpus.py extract --id {source.id} -->"
    return f"---\n{head}\n---\n\n{note}\n\n{body}"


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
    pages = drop_page_numbers(pdf_pages(source.path))
    report = None
    if source.clean is not None:
        pages, report = clean_article(pages, source.clean)
    return render(source, pages, pdftotext_version()), report


def write_text_file(source: Source) -> Path:
    text, report = extract_text(source)
    if report is not None and (0 in report.block_hits or 0 in report.line_hits):
        raise ValueError(f"{source.id}: 有清洗规则命中 0 次 {report}，先核对 sources.toml")
    TEXT_DIR.mkdir(parents=True, exist_ok=True)
    source.text_path.write_text(text, encoding="utf-8")
    return source.text_path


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
    ex = sub.add_parser("extract")
    ex.add_argument("--id")
    args = ap.parse_args(argv)

    sources = load_sources()
    if args.cmd == "status":
        return cmd_status(sources)
    if args.cmd == "verify":
        return cmd_verify(sources)
    return cmd_extract(sources, args.id)


if __name__ == "__main__":
    sys.exit(main())
