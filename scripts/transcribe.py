#!/usr/bin/env python3
"""语音转写：视频 → corpus/asr/<id>.jsonl（识别原始结果，生成物）。

    .venv/bin/python scripts/transcribe.py --id <id>
    .venv/bin/python scripts/transcribe.py --all       # 所有 status=needs_asr 的条目

第一行是元数据（模型、模型版本号、解码参数），之后每段一条 {start, end, text, avg_logprob, no_speech_prob, words}，words 为 [[start, end, 字词, 概率]]。
SRT 字幕和可读文本由 `corpus.py build` 从 jsonl 生成。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from importlib.metadata import version
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import corpus  # noqa: E402
from corpus import Status  # noqa: E402

MODEL_REPO = "Systran/faster-whisper-large-v3"
# 钉死模型版本：换模型版本 = 转写结果整体变化，要显式改这里并重跑全部视频。
MODEL_REVISION = "edaa852ec7e145841d8ffdb056a99866b5f0a478"

DECODE = {
    "language": "zh",
    "beam_size": 5,
    "vad_filter": True,
    # large-v3 对中文常输出繁体或不带标点；用提示词把输出拉向简体加标点。
    "initial_prompt": "以下是普通话的访谈录音，使用简体中文，带标点符号。",
    # 关掉跨段上下文：开着时一段幻听会被下一段当成前文，连锁重复同一句话。
    "condition_on_previous_text": False,
    # 逐字时间戳：Whisper 一段可长达 30 秒以上，和画面字幕逐条对照需要字级时间。
    "word_timestamps": True,
}


def run(source: corpus.Source, model) -> Path:
    if source.status not in (Status.NEEDS_ASR, Status.TRANSCRIBED):
        raise ValueError(f"{source.id}: status={source.status.value}，不走转写")
    if corpus.sha256_of(source.path) != source.sha256:
        raise ValueError(f"{source.id}: 原始文件 sha256 与登记不符")

    out = corpus.ASR_DIR / f"{source.id}.jsonl"
    tmp_out = out.with_suffix(".jsonl.partial")
    corpus.ASR_DIR.mkdir(parents=True, exist_ok=True)
    t0 = time.monotonic()
    segments, info = model.transcribe(str(source.path), **DECODE)
    meta = {
        "id": source.id,
        "source_sha256": source.sha256,
        "engine": f"faster-whisper {version('faster-whisper')}",
        "model": MODEL_REPO,
        "model_revision": MODEL_REVISION,
        "decode": DECODE,
        "duration": round(info.duration, 3),
    }
    with tmp_out.open("w", encoding="utf-8") as f:
        f.write(json.dumps(meta, ensure_ascii=False) + "\n")
        for seg in segments:
            rec = {
                "start": round(seg.start, 2),
                "end": round(seg.end, 2),
                "text": seg.text.strip(),
                "avg_logprob": round(seg.avg_logprob, 4),
                "no_speech_prob": round(seg.no_speech_prob, 4),
                "words": [[round(w.start, 2), round(w.end, 2), w.word, round(w.probability, 3)]
                          for w in seg.words or []],
            }
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            f.flush()
    tmp_out.replace(out)
    print(f"{source.id}: 音频 {info.duration:.0f}s，耗时 {time.monotonic() - t0:.0f}s", file=sys.stderr)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--id")
    g.add_argument("--all", action="store_true")
    args = ap.parse_args()
    sources = [s for s in corpus.load_sources() if s.status in (Status.NEEDS_ASR, Status.TRANSCRIBED)]
    targets = sources if args.all else [s for s in sources if s.id == args.id]
    if not targets:
        print(f"没有 needs_asr 的条目：{args.id}", file=sys.stderr)
        return 1

    from faster_whisper import WhisperModel
    from huggingface_hub import snapshot_download

    path = snapshot_download(MODEL_REPO, revision=MODEL_REVISION)
    model = WhisperModel(path, device="cpu", compute_type="int8", cpu_threads=os.cpu_count() or 4)
    for s in targets:
        print(f"写入 {run(s, model).relative_to(corpus.ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
