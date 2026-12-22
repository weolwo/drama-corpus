# drama-corpus

微短剧创作用的素材语料库。当前主题：雷军 / 小米，以及与之交锋的人和事（周鸿祎、董明珠、华为余承东、尊湃芯片案等）。

## 目录

```
sources.toml              素材登记表，唯一的事实来源：每份素材的出处、立场、sha256、处理状态
raw/                      原始文件（PDF、网页 HTML、纯文本、Markdown、视频、截图），不进 git，只在本机
corpus/text/<id>.md           可读全文：书、文章、截图、视频转写都在这里（生成物，勿手改）
corpus/text/<id>.screen.md    视频画面上的图文，按屏分段（生成物）
corpus/transcripts/<id>.srt   语音转写字幕；<id>.hardsub.srt 是画面字幕 OCR 整理出的字幕（生成物）
corpus/compare/<id>.md        画面字幕与语音转写逐条对照表（生成物）
corpus/ocr/<id>.jsonl         扫描件、截图的 OCR 原始结果：逐行文字、坐标、置信度
corpus/asr/<id>.jsonl         语音识别原始结果：逐段文字、逐字时间、置信度
corpus/hardsub/<id>.jsonl     画面字幕区逐帧 OCR 原始结果（每秒 2 帧）
corpus/screen/<id>.jsonl      视频整帧 OCR 原始结果（每秒 1 帧）
scripts/corpus.py             流水线：status / verify / extract / build（只用标准库）
scripts/ocr.py                OCR：扫描件、截图、画面字幕（--hardsub）、画面图文（--onscreen），需 .venv
scripts/transcribe.py         语音转写（faster-whisper large-v3），需 .venv
tests/                    守卫测试
docs/gemini-schema-mapping.md 云盘 Gemini 语料总表 M01–M39 与仓库 id 的对照，以及它在仓库里找不到出处的说法
```

## 流水线

| 素材 | 路径 | 命令 |
|---|---|---|
| 有文字层的 PDF | raw → `corpus/text/` | `python3 scripts/corpus.py extract` |
| 网页 HTML、纯文本、Markdown | raw → `corpus/text/`（整篇记为 p.1；Markdown 原样保留，表格不拆） | 同上；HTML 要写 `[source.html] container`（正文区元素的 class） |
| 扫描件、截图 | raw → `corpus/ocr/*.jsonl` → `corpus/text/` | `.venv/bin/python scripts/ocr.py --id X`，再 `corpus.py build` |
| 视频语音 | raw → `corpus/asr/*.jsonl` → `corpus/text/` + `corpus/transcripts/` | `.venv/bin/python scripts/transcribe.py --id X`，再 `corpus.py build` |
| 视频画面字幕 | raw → `corpus/hardsub/*.jsonl` → `*.hardsub.srt` + `corpus/compare/` | `ocr.py --hardsub --id X`（需 `[source.hardsub]`） |
| 视频画面图文 | raw → `corpus/screen/*.jsonl` → `corpus/text/<id>.screen.md` | `ocr.py --onscreen --id X`（需 `[source.onscreen]`） |

OCR 和转写慢，结果还随模型版本变化，所以识别原始结果单独存一层 jsonl。从 jsonl 排成文本是确定性的：
测试不跑模型，也能逐字复核 `text/` 和 `transcripts/` 没被手改。

```bash
python3 scripts/corpus.py status      # 看每份素材处理到哪一步
python3 scripts/corpus.py verify      # 按 sha256 核对 raw/ 下的原始文件
python3 -m unittest discover -s tests -v
```

### 识别环境

```bash
uv venv --python 3.12 .venv
uv pip sync --python .venv/bin/python requirements.txt
```

- 依赖版本锁在 `requirements.txt`（由 `requirements.in` 生成，别手改）。固定用 Python 3.12：onnxruntime 没有 3.15 的包，rapidocr 要求 Python 低于 3.13。
- 转写模型 `Systran/faster-whisper-large-v3` 的版本钉在 `scripts/transcribe.py`，第一次运行会下载到 `~/.cache/huggingface`（约 2.9GB）。纯 CPU 运行。

换一台机器时，把原始文件按 `sources.toml` 里的 `path` 放回 `raw/`，再跑 `verify`。缺原始文件时，依赖 raw 的测试会 skip 并列出缺了哪些文件，其余测试照常跑。

## 生成文本的格式

- 开头是 front matter：`id`、`title`、`perspective`（立场）、`source_sha256`、生成工具与模型版本，书和截图有 `pages`，视频有 `duration`。
- 书、文章、截图：每页开头有 `<!-- p.N -->` 锚点，N 是**这份 PDF 的页序**，不是纸书页码。引用时写 `id + p.N`，可以回原文件核对。
- 视频：每段一行，开头是 `[时:分:秒]` 时间戳，对应原视频；识别置信度低的段落末尾标 `<!-- 低置信 -->`（段内逐字概率平均值 < 0.7，或 avg_logprob < -1）。
- 对照表：一条画面字幕一行，配同一时段的转写文字和一致度（去掉标点后的字符相似度）；低于 0.6 的标 ⚠。
- 画面图文：开头「常驻文字」一节列出台标、水印和一直挂着的标题条（每类一次，注明出现在多少比例的帧里）；之后「逐屏」每屏一节，标题是起止时间，连续相同的画面合为一屏，取文字最全的一帧，字幕区和常驻文字不再重复。

已知误差：

- PDF 文字层按行宽还原段落：一段的最后一行恰好写满时，会和下一段粘在一起（如张宏涛那本有几处「……如是说」与下一节的「背景介绍」粘连）；快满且行尾不是句末标点的行按未完处理，接下一行；网页文章里绕图排的窄栏会被拆成碎段（华为那篇第 1 页开头一小段）。
- OCR 有错字，生僻字容易漏（例：「剽窃」识别成「窃」），破折号常认成「一」，英文词间空格会被吞掉；front matter 的 `ocr_low_confidence_ratio` 是低置信行的占比，逐行分数在 jsonl 里。
- 截图另按 2 倍放大识别一遍补小字（嵌入的网页截图、幻灯片），太糊的字仍认不出。
- 语音转写对人名、术语、带背景音乐的二创剪辑都容易听错。有画面字幕的视频看 `corpus/compare/`，字幕往往比转写准；要逐字引用时，回原视频核对。
- 画面字幕区里偶尔混进人名条、花字、标题卡（如董明珠片段开头的「SB·周富源」、纪录片的「小米八周年晚宴」），在对照表里表现为一致度低的行。
- 配乐下的旁白常被语音转写的静音检测跳过（纪录片约 100 条字幕在同时段没有转写），这时以画面字幕为准。
- 只有配乐、没有人声的视频在 `sources.toml` 写 `speech = false`，转写为空，内容看画面图文。
- 常驻文字多是艺术字台标，列出的写法常有错字（「遇见大咖」认成「围见大水」）。

## 加素材

1. 原始文件放进 `raw/<books|articles|videos|images>/`。
2. 在 `sources.toml` 加一条 `[[source]]`（`sha256sum` 算校验和），填 `perspective`。
3. 按上面的流水线跑对应命令，把 `status` 改成完成后的值（`extracted` / `ocred` / `transcribed`）；网页打印的 PDF 还要写 `[source.clean]` 规则，网页 HTML 原件写 `[source.html] container`。
4. 跑测试。

## 改编须知

素材全部涉及真实人物和企业。`perspective` 字段区分了当事人自述、第三方传记、媒体观点和网传未证实的说法；社交平台截图一律记为网传未证实。写成剧情时，把它们当作「谁这么说」，而不是「事实如此」。书籍为受版权保护的出版物，仓库须保持私有，只供内部创作参考。
