# drama-corpus

微短剧创作用的素材语料库。当前主题：雷军 / 小米（附带华为余承东相关的一篇）。

## 目录

```
sources.toml          素材登记表，唯一的事实来源：每份素材的出处、立场、sha256、处理状态
raw/                  原始文件（PDF、视频），不进 git，只在本机
corpus/text/<id>.md   从 PDF 抽出的全文（生成物，勿手改）
scripts/corpus.py     流水线：status / verify / extract
tests/                守卫测试
```

## 用法

依赖：Python ≥ 3.11（只用标准库）、poppler 的 `pdftotext`。

```bash
python3 scripts/corpus.py status      # 看每份素材处理到哪一步
python3 scripts/corpus.py verify      # 按 sha256 核对 raw/ 下的原始文件
python3 scripts/corpus.py extract     # 重新生成 corpus/text/
python3 -m unittest discover -s tests -v
```

换一台机器时，把原始文件按 `sources.toml` 里的 `path` 放回 `raw/`，再跑 `verify`。缺原始文件时，依赖 raw 的测试会 skip 并列出缺了哪些文件，其余测试照常跑。

## 生成文本的格式

- 开头是 front matter：`id`、`title`、`perspective`（立场）、`source_sha256`、`pages`、生成工具版本。
- 正文按段落排，每页开头有 `<!-- p.N -->` 锚点，N 是**这份 PDF 的页序**，不是纸书页码（多数是电子书转出来的 PDF）。引用时写 `id + p.N`，可以回原文件核对。
- 段落是按行宽还原的：满宽的行接下一行，窄行结束一段。已知误差：一段的最后一行恰好写满时，会和下一段粘在一起；网页文章里绕图排的窄栏会被拆成碎段（华为那篇第 1 页开头一小段）。

## 加素材

1. 原始文件放进 `raw/<books|articles|videos>/`。
2. 在 `sources.toml` 加一条 `[[source]]`（`sha256sum` 算校验和），填 `perspective`。
3. 有文字层的 PDF，把 `status` 设成 `extracted`，然后跑 `extract`；网页打印的 PDF 还要写 `[source.clean]` 规则。
4. 跑测试。

## 改编须知

素材全部涉及真实人物和企业。`perspective` 字段区分了当事人自述、第三方传记、媒体观点和网传未证实的说法。写成剧情时，把它们当作「谁这么说」，而不是「事实如此」。书籍为受版权保护的出版物，仓库须保持私有，只供内部创作参考。

## 待办

| 素材 | 状态 | 缺什么 |
|---|---|---|
| 雷军：创业没有时间表 | `needs_ocr` | 274 页扫描件，需要 OCR |
| 4 个视频 | `needs_asr` | 需要语音转写；产出计划放在 `corpus/transcripts/<id>.srt`，另出一份带时间戳的 `.md` |

本机目前没有 OCR 和转写工具（没有 tesseract / whisper，也没有 GPU）。
