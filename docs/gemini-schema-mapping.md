# Gemini 语料总表 M01–M39 与本仓库的对照

> **已停止维护（2026-12-23）**：项目改按云盘「商战修仙微剧_V2工程项目」的四层结构（00_corpus / 01_prd / 02_ssot / 03_scripts / 04_builds）推进。
> 这份对照只对下文的 Schema V1.0 成立，不随 V1.1 及之后的版本更新，下面的核对结论也不再重核。
> `GeminiMappingTest` 保留，只为在仓库 id 改名时，防止这里指向已不存在的条目。

对照对象：云盘文档[《商战修仙微剧_语料库与设定总表_SchemaV1.0》](https://docs.google.com/document/d/1bERTTj8KtdkY-0EsGvc8uSpQafn1zY3HiunOH7jlvm8/edit)
第二章「语料库全量清点与信源分级」的 M01–M39（V1.0 封库于 2026-12-21）。核对日期 2026-12-22。

- 事实以本仓库为准：`sources.toml` 是登记表，引用时写仓库 id + `p.N` 或时间戳，回原文件核对。
  Gemini 总表里的数字、引语和定级，没有在这里列出仓库出处的，都当作 Gemini 自己的说法。
- Gemini 总表另有更新时，这份对照不会自动跟着变，要回来重核。
- `tests/test_corpus.py` 的 `GeminiMappingTest` 会断言：M01–M39 每个编号恰好占一行，表里写的仓库 id 都在 `sources.toml` 里。

## 对照表

| 编号 | Gemini 总表里的素材 | 仓库 id | 备注 |
|---|---|---|---|
| M01 | 《麒麟传说第一部_内战》上/中/下 | `video-qilin-chuanshuo-neizhan-shang` `video-qilin-chuanshuo-neizhan-zhong` `video-qilin-chuanshuo-neizhan-xia` | 三幕描述与原片不符，见下文 |
| M02 | 华为内部讲话视频疯传（万维读者网）+ 同文 PDF | `article-huawei-yuchengdong-neibu-jianghua` | |
| M03 | 万字小米骂架史（新浪财经） | `article-xiaomi-majia-shi` | |
| M04 | 小米创业思考 | `book-xiaomi-chuangye-sikao` | Gemini 读了前 197 页，仓库是 362 页全文 |
| M05 | 顺势而为：雷军传（采文） | `book-leijun-shunshi-caiwen` `book-leijun-shunshi-caiwen-alt` | 正本选择相反，见下文 |
| M06 | 雷军传：站在风口上（陈润） | `book-leijun-fengkou-chenrun` | 仓库抽取了原 PDF 全部 224 页 |
| M07 | 雷军 创业没有时间表（胡以贵） | `book-leijun-chuangye-meiyou-shijianbiao` | Gemini 读到约 p.168，仓库是 274 页全文（OCR） |
| M08 | 雷军 我比别人多努力了一点点（张宏涛） | `book-leijun-nuli-zhanghongtao` | |
| M09 | 小米之道（克莱·舍基） | `book-xiaomi-zhi-dao` | |
| M10 | 小米内部纪录片《一团火》 | `video-xiaomi-neibu-jilupian` | |
| M11 | B 站发布会混剪（2012—2019） | `video-xiaomi-fabuhui-jijin` | |
| M12 | 央视财经乌镇专访雷军 _1 / _2 | `video-yangcai-zhuanfang-leijun` | 仓库是一个 37 分钟文件，含循环宣传片，见下文 |
| M13 | 21 世纪经济报道·车间对谈（一刀未剪） | `video-leijun-huiying-yulun-21cbh` | |
| M14 | 尊湃案（文本摘要） | — | 仓库没有原件；部分数字见 `image-zunpai-zhangkun-panjue`，见下文 |
| M15 | 董明珠人才大会演讲片段 | `video-dongmingzhu-xgw2019-leijun` | |
| M16 | 《遇见大咖》董明珠访谈片段 | `video-dongmingzhu-cctv2-yujian-daka` | |
| M17 | 雷军造车外饰与发布会自述访谈 | `video-leijun-fangtan-cybertruck` | id 沿用旧暂定名，见下文 |
| M18 | 「抄｜超」锐评片段 | `video-yanjiang-chaozuoye-chuangxin` | |
| M19 | 《雷军访谈》作息与晨跑片段 | `video-leijun-fangtan-shuimian` | 两边都推测与 M17 同场 |
| M20 | 宴会圆桌无声合影视频 | `video-yanhui-xianchang-0514` | 人物身份仓库无出处，见下文 |
| M21 | 中国芯吧帖子（玄戒 O1） | `image-arm-xuanjie-o1-zhongguoxinba` | |
| M22 | 小米_邹龙俊 / 王思聪微博拼图 | `image-weibo-zoulongjun-wangsicong` | |
| M23 | 小米_邹師傅大模型微博 | `image-weibo-zoushifu-damoxing` | |
| M24 | 雷军乡镇探店微博 | `image-weibo-leijun-yichuan-shoujidian` | |
| M25 | 9·15 晨跑合影争议截屏 | `image-weibo-gamerxiaoyao-xiaomi-heying` | 「9 名高管」仓库无出处，见下文 |
| M26 | SsTalk 尊湃图文 | `image-zunpai-zhangkun-panjue` | |
| M27 | 尊湃企业信息页截图 | `image-zunpai-qiye-xinxi` | |
| M28 | @鹏程蛇口 尊湃时间线 | `image-wifi-xinpian-qinquan-shijian` | |
| M29 | 澎湃 VS 尊湃 | `image-pengpai-vs-zunpai` | |
| M30 | 一往无前（范海涛） | `book-yiwangwuqian-fanhaitao` | Gemini 读了前 183 页，仓库是 362 页全文 |
| M31 | 抖音二创：余承东早餐局原声 | `video-yuchengdong-zhicai-xiaomi-douyin` | |
| M32 | 《遇见大咖》余承东专访 | `video-cctv2-yujian-daka-huawei` | |
| M33 | 余承东外媒英文群访（ARM 授权） | `video-yuchengdong-waimei-caifang-arm` | |
| M34 | 余承东 2024 西北工业大学毕业典礼演讲 | `video-xibeigongye-2024-yanjiang` | |
| M35 | 任正非 2019-05-21 采访纪要（爱思想） | `article-renzhengfei-20190521-caifang-jiyao` | Gemini 只读到第 6 题，仓库是 42 题全文 |
| M36 | 任正非 2021-05-08 金牌员工座谈（爱思想） | `article-renzhengfei-20210508-jinpai-yuangong` | |
| M37 | 人民日报 2025-06-10 对话任正非 | `article-renmin-ribao-20250610-duihua-renzhengfei` | |
| M38 | 2018 上市前 99 亿股权激励与「不知情」风波 | — | 仓库没有原件，见下文 |
| M39 | 中美贸易战华为时间轴与华为小米财报研究汇总 | `article-huawei-xiaomi-caibao-yanjiu-huizong` | 可信度定级相反，见下文 |

仓库有、Gemini 总表没有：`book-leijun-jinshan-xiaomi-chuyaling`（褚亚玲《雷军：从金山软件到小米手机》，260 页）；
2026-12-23 从云盘 00_corpus 收录的三篇汇总 `article-pengpai-xuanjie-qilin-xinpian-fazhanshi`
`article-weichuangli-mengwanzhou-zhicai-chayi` `article-yuchengdong-xiaomi-zaoche-leijun-renshe`
（云盘上的 Schema V1.1 仍只编到 M39，也没有给它们编号）。

## Gemini 的说法在仓库里找不到出处

- **M14 尊湃案**：仓库只有 `image-zunpai-zhangkun-panjue`（抖音号 SsTalk 整理的图文，网传未证实），
  能查到「张琨判 6 年、罚金 300 万、冻结资金 9965 万、14 人被判、40 个技术点与海思密点 90% 以上同一」。
  Gemini 写的「2023-04-19 收网、扣 7 台服务器、估值 3.17 亿、4 名高管 3～5 年及罚金、其余 9 人缓刑、累计罚金 1350 万、
  2025-07-28 一审生效」在仓库里都没有出处。剧本第 5 集的「七口宝鼎」取自其中的「7 台服务器」。
- **M38 99 亿与「不知情」**：仓库没有招股书、发布会或公告原件，8 本书里也检索不到「不知情」「99 亿」相关记载。
  能查到的只有另一端：2018-04-25 武汉大学发布会通过「硬件综合净利润率永远不超过 5%」决议
  （`book-xiaomi-chuangye-sikao` p.35、p.324）。「授股早于这次发布会 23 天」没有仓库出处。
- **M20 宴会视频的人物**：画面识别只得到水印「鹤林文」「bilibili」和「公布时间：5月14日」，没有人名。
  「马斯克、库克」是 Gemini 认的；仓库登记时约定画面人物不凭长相认定。
- **M25 合影人数**：截图 OCR 里没有人数，「9 名高管」要看原图。

## 两边记法或内容不一致

- **M01 三幕结构**：Gemini 写成每集约 60 秒的三幕（前 10 秒施压 → 中 20 秒代理人挑衅 → 后 30 秒反杀）。
  按画面字幕，三幕跨三集展开：上集施压、选出代理人；中集代理人得势、主角神功大成；下集反派问责代理人。
  上集后半段是在选代理人，没有反杀。台词里开口的有美丽帝君、龙华帝尊、猴子、帝君的下属和「大王万岁」的猴群，
  Gemini 说的「3 个开口角色」偏少；「2 个大场景」从文字看不出来，没核实。
- **M05 正本**：同一本书两个 PDF。Gemini 以 136 页版为正本、269 页版为重复件；仓库反过来，正本 `book-leijun-shunshi-caiwen` 是 269 页版。
- **M12 时长**：Gemini 记为上下两集 12 分 30 秒 + 12 分 24 秒，第 3 段循环宣传片已剔除；
  仓库是一个 37 分 21 秒的文件，约 25 分钟之后是循环宣传片，转写在这段里幻听出「请不吝点赞 订阅 转发」之类，引用时跳过。
- **M17 标题**：仓库最初暂定为「谈 Cybertruck」，转写内容主要是汽车外观设计（「颜值是王道」、轮毂、被骂抄袭），
  Cybertruck 只在 00:02:49、00:04:23 两处提到。标题已改为「谈小米汽车外观设计」，与 Gemini 的「造车外饰与发布会自述」一致；
  id 仍是 `video-leijun-fangtan-cybertruck`，没有跟着改。
- **M39 定级**：Gemini 记为「财务硬数据与制裁时间轴权威层（A 档）」；仓库记为「网传未证实」，引用具体数字前要回官方财报核对。
  剧本用到的 1,137 亿、25.1%、0.19 倍对 8.82 倍等都出自这份，与仓库文本一致，但都还没和官方年报核对。

## Gemini 没读全、仓库有全文的例子

Gemini 在 M30 记「未见『去三星喝红酒』（大概率在未提取的第 7—8 章）」，这段在 `book-yiwangwuqian-fanhaitao` p.220。
需要 M04、M07、M30、M35 后半部分的素材，直接查仓库全文。
