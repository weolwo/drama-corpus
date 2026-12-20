#!/usr/bin/env python3
"""OCR：扫描版 PDF / 截图 → corpus/ocr/<id>.jsonl；视频画面字幕 → corpus/hardsub/<id>.jsonl（识别原始结果，生成物）。

    .venv/bin/python scripts/ocr.py --id <id>              # 单个扫描件/截图
    .venv/bin/python scripts/ocr.py --all                  # 所有 needs_ocr / ocred 的条目
    .venv/bin/python scripts/ocr.py --hardsub --id <id>    # 单个视频的画面字幕
    .venv/bin/python scripts/ocr.py --hardsub --all        # 所有配了 [source.hardsub] 的视频
    .venv/bin/python scripts/ocr.py --onscreen --all       # 所有配了 [source.onscreen] 的视频（整帧画面图文）

OCR 慢（扫描书约 4 秒/页）且依赖模型版本，所以把识别结果原样存下来：
每行一条 JSON，第一行是元数据，之后每页一条 {page, width, height, lines:[[x0,y0,x1,y1,text,score]...]}。
从 jsonl 排成 Markdown 是确定性的纯函数，在 corpus.py 里（`corpus.py build`），测试可以不跑 OCR 就复核。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from importlib.metadata import version
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import corpus  # noqa: E402
from corpus import Kind, Status  # noqa: E402

# 200 dpi 灰度：扫描件原图约 235 ppi，再高没有增益，只多耗时间。
PDF_DPI = 200
# 关掉方向分类器：它会把个别正向行误判为倒置、翻转后识别成空串，表现为整行漏掉
# （《创业没有时间表》第 7 页实测，开着漏 1 行、关掉补回）。本库的扫描件和截图都是正向的。
USE_CLS = False


# 截图里嵌着的小图（网页截图、幻灯片、配图招牌）字很小，原尺寸常识别成乱码；放大 2 倍再识别一遍，
# 结果单独存为 lines_x2（坐标已换算回原图），由 corpus.py 合并。3 倍实测和 2 倍没有差别，只多耗时间。
IMAGE_UPSCALE = 2


def _ocr_array(engine, rgb, scale: int = 1) -> list[list]:
    import numpy as np

    result, _ = engine(np.asarray(rgb)[:, :, ::-1], use_cls=USE_CLS)  # RapidOCR 吃 BGR
    lines = []
    for box, text, score in result or []:
        xs = [p[0] / scale for p in box]
        ys = [p[1] / scale for p in box]
        lines.append([round(min(xs)), round(min(ys)), round(max(xs)), round(max(ys)), text, round(float(score), 4)])
    return lines


def _ocr_image(engine, path: Path, upscale: int = 1) -> dict:
    from PIL import Image

    with Image.open(path) as im:
        width, height = im.size
        rgb = im.convert("RGB")
    rec = {"width": width, "height": height, "lines": _ocr_array(engine, rgb)}
    if upscale > 1:
        big = rgb.resize((width * upscale, height * upscale), Image.LANCZOS)
        rec[f"lines_x{upscale}"] = _ocr_array(engine, big, scale=upscale)
    return rec


def run(source: corpus.Source) -> Path:
    from rapidocr_onnxruntime import RapidOCR

    if source.status not in (Status.NEEDS_OCR, Status.OCRED):
        raise ValueError(f"{source.id}: status={source.status.value}，不走 OCR")
    if corpus.sha256_of(source.path) != source.sha256:
        raise ValueError(f"{source.id}: 原始文件 sha256 与登记不符")

    engine = RapidOCR()
    meta = {
        "id": source.id,
        "source_sha256": source.sha256,
        "engine": f"rapidocr-onnxruntime {version('rapidocr-onnxruntime')}",
        "dpi": PDF_DPI if source.kind is Kind.BOOK else None,
        "use_cls": USE_CLS,
        "upscale": IMAGE_UPSCALE if source.kind is Kind.IMAGE else None,
    }
    out = corpus.OCR_DIR / f"{source.id}.jsonl"
    tmp_out = out.with_suffix(".jsonl.partial")
    corpus.OCR_DIR.mkdir(parents=True, exist_ok=True)
    with tmp_out.open("w", encoding="utf-8") as f:
        f.write(json.dumps(meta, ensure_ascii=False) + "\n")
        if source.kind is Kind.IMAGE:
            rec = {"page": 1, **_ocr_image(engine, source.path, upscale=IMAGE_UPSCALE)}
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        else:
            pages = int(next(
                ln.split()[-1] for ln in subprocess.run(
                    ["pdfinfo", str(source.path)], capture_output=True, text=True, check=True,
                ).stdout.splitlines() if ln.startswith("Pages:")
            ))
            with tempfile.TemporaryDirectory() as td:
                for n in range(1, pages + 1):
                    png = Path(td) / "page"
                    subprocess.run(
                        ["pdftoppm", "-f", str(n), "-l", str(n), "-r", str(PDF_DPI), "-gray",
                         "-singlefile", "-png", str(source.path), str(png)],
                        check=True,
                    )
                    rec = {"page": n, **_ocr_image(engine, png.with_suffix(".png"))}
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    f.flush()
                    print(f"{source.id} {n}/{pages}", file=sys.stderr)
    # 先写 .partial 再改名：中途被打断不会留下一个看起来完整的半成品。
    tmp_out.replace(out)
    return out


# 画面字幕每秒抽 2 帧：字幕一般停留 1.5 秒以上，2 帧/秒不会漏条，再密只是重复识别同一条。
HARDSUB_FPS = 2


def run_hardsub(source: corpus.Source) -> Path:
    """视频画面字幕 → corpus/hardsub/<id>.jsonl。只识别 [source.hardsub] 配置的那条横带。"""
    from rapidocr_onnxruntime import RapidOCR

    if source.hardsub_band is None:
        raise ValueError(f"{source.id}: 没有配置 [source.hardsub]")
    if corpus.sha256_of(source.path) != source.sha256:
        raise ValueError(f"{source.id}: 原始文件 sha256 与登记不符")
    lo, hi = source.hardsub_band
    duration = float(subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(source.path)],
        capture_output=True, text=True, check=True,
    ).stdout)
    engine = RapidOCR()
    meta = {
        "id": source.id,
        "source_sha256": source.sha256,
        "engine": f"rapidocr-onnxruntime {version('rapidocr-onnxruntime')}",
        "use_cls": USE_CLS,
        "fps": HARDSUB_FPS,
        "band": [lo, hi],
        "duration": round(duration, 3),
    }
    out = corpus.HARDSUB_DIR / f"{source.id}.jsonl"
    tmp_out = out.with_suffix(".jsonl.partial")
    corpus.HARDSUB_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as td, tmp_out.open("w", encoding="utf-8") as f:
        f.write(json.dumps(meta, ensure_ascii=False) + "\n")
        subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(source.path),
             "-vf", f"fps={HARDSUB_FPS},crop=iw:ih*{hi - lo}:0:ih*{lo}", "-q:v", "2",
             str(Path(td) / "%06d.jpg")],
            check=True,
        )
        frames = sorted(Path(td).glob("*.jpg"))
        if not frames:
            raise ValueError(f"{source.id}: ffmpeg 没抽出任何帧")
        for i, jpg in enumerate(frames):
            rec = _ocr_image(engine, jpg)
            if rec["lines"]:
                # fps 滤镜输出的第 i 帧对应 i / fps 秒。
                f.write(json.dumps({"t": round(i / HARDSUB_FPS, 2), **rec}, ensure_ascii=False) + "\n")
    tmp_out.replace(out)
    return out


def run_onscreen(source: corpus.Source) -> Path:
    """视频画面图文：整帧 OCR → corpus/screen/<id>.jsonl。原样保留整帧结果，字幕区在 build 时才排除。"""
    from rapidocr_onnxruntime import RapidOCR

    if source.onscreen_fps is None:
        raise ValueError(f"{source.id}: 没有配置 [source.onscreen]")
    if corpus.sha256_of(source.path) != source.sha256:
        raise ValueError(f"{source.id}: 原始文件 sha256 与登记不符")
    fps = source.onscreen_fps
    duration = float(subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(source.path)],
        capture_output=True, text=True, check=True,
    ).stdout)
    engine = RapidOCR()
    meta = {
        "id": source.id,
        "source_sha256": source.sha256,
        "engine": f"rapidocr-onnxruntime {version('rapidocr-onnxruntime')}",
        "use_cls": USE_CLS,
        "fps": fps,
        "duration": round(duration, 3),
    }
    out = source.screen_path
    tmp_out = out.with_suffix(".jsonl.partial")
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as td, tmp_out.open("w", encoding="utf-8") as f:
        f.write(json.dumps(meta, ensure_ascii=False) + "\n")
        subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(source.path),
             "-vf", f"fps={fps}", "-q:v", "2", str(Path(td) / "%06d.jpg")],
            check=True,
        )
        frames = sorted(Path(td).glob("*.jpg"))
        if not frames:
            raise ValueError(f"{source.id}: ffmpeg 没抽出任何帧")
        for i, jpg in enumerate(frames):
            rec = _ocr_image(engine, jpg)
            if rec["lines"]:
                f.write(json.dumps({"t": round(i / fps, 2), **rec}, ensure_ascii=False) + "\n")
    tmp_out.replace(out)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--id")
    g.add_argument("--all", action="store_true")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--hardsub", action="store_true", help="识别视频画面字幕，而不是扫描件/截图")
    mode.add_argument("--onscreen", action="store_true", help="视频整帧识别画面图文")
    args = ap.parse_args()
    if args.onscreen:
        sources = [s for s in corpus.load_sources() if s.onscreen_fps is not None]
        job = run_onscreen
    elif args.hardsub:
        sources = [s for s in corpus.load_sources() if s.hardsub_band is not None]
        job = run_hardsub
    else:
        sources = [s for s in corpus.load_sources() if s.status in (Status.NEEDS_OCR, Status.OCRED)]
        job = run
    targets = sources if args.all else [s for s in sources if s.id == args.id]
    if not targets:
        print(f"没有可处理的条目：{args.id}", file=sys.stderr)
        return 1
    for s in targets:
        print(f"写入 {job(s).relative_to(corpus.ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
