# QQNT Bot 项目说明

> 把本地 AI 接进真实 QQ 账号（小号）的群聊/私聊，做成一个"像群友"的聊天机器人。
> 项目根目录：`D:\QQNTBOT`　最后更新：2026-11-17
> 模型服务在 `D:\LLM`（**只调用，不改它的源文件**）

---

## 1. 这是什么

一个跑在自己电脑上的 QQ 机器人，用真实 QQ 账号登录（非官方 bot、非协议库），
背后接的是本地的 9B 大模型。它不像客服，而像一个固定的群友：

- 有固定人设（写在 `data\persona.json`，控制台可改，本文档不复述具体内容）
- 会判断"这句话该不该接"，不是每条都回
- 有长期记忆，记得住每个人的事
- 能读图（OCR）、能发表情包、会搜网
- 冷场时会自己找个话题

**设计取向**：宁可少说、说错话，也不刷屏；宁可装死，也不编事实。

---

## 2. 总体架构

```
QQNT 9.9.25（替换过 QQ.exe + dbghelp.dll 绕过文件校验）
 └─ resources/app/package.json → loadNapCat.js
     └─ NapCat 核心（跑在 QQ 进程内，单进程模式）
         └─ OneBot v11 反向 WS → 127.0.0.1:6199
             └─ AstrBot 4.29.4（Python，独立 venv）
                 ├─ 主模型   → 8080  llama.cpp 路由（9B，128K）
                 ├─ 判官     → 8082  Qwen3-1.7B，CPU，只输出 0/1
                 ├─ 读图     → 8083  PaddleOCR-VL-1.6（常驻）
                 │    └─ 缓存代理 → 8084（哈希去重）
                 ├─ 向量     → 8097  bge-small-zh（NPU）
                 ├─ 语音     → 8096  Whisper small int8（NPU）
                 ├─ 联网     → 9000  SearXNG（Docker）
                 ├─ 记忆     → data\memory.db（SQLite）
                 └─ 控制台   → 6190  本项目 dashboard
```

**为什么 OCR 单独一个进程**：路由是 `--models-max 1`，同一个端口换模型会把 9B 挤掉。
读图如果走 8080，每读一张图就要重新加载 9B（十几秒），所以给它独立端口常驻。

---

## 3. 端口与服务

| 端口 | 组件 | 常驻内存 | 典型延迟 |
|---|---|---|---|
| 8080 | llama.cpp 路由（主模型） | ~9.7 GB | 首字 1~2s，18 t/s |
| 8082 | 判官 Qwen3-1.7B Q8 | 1.8 GB | 0.13s（GPU）/ 0.47s（CPU） |
| 8083 | OCR PaddleOCR-VL | ~2 GB | 0.13s（热）/ 1.2s（冷） |
| 8084 | 图片缓存代理 | ~60 MB | 0.009s（命中） |
| 8097 | 向量服务 | ~0.5 GB | 20ms |
| 8096 | 语音识别 Whisper（NPU） | ~0.6 GB | 0.3s（6.6s 语音） |
| 9000 | SearXNG（Docker） | ~150 MB | 1~2s |
| 6185 | AstrBot 面板 | 随 AstrBot | `astrbot` / `qqbot2026` |
| 6190 | 控制台 | ~80 MB | — |
| 6199 | OneBot WS | 随 AstrBot | — |
| 6099 | NapCat WebUI | 随 QQ | token 在 `apps\NapCat\config\webui.json` |

---

## 4. 一条消息的完整链路

```
群消息
 ├─ 白名单检查（不在白名单 → 直接丢弃；私聊提示"未授权"）
 ├─ 是不是 @ / 唤醒？
 │    ├─ 是 → 排队（不丢弃），计入回复预算
 │    └─ 否 → 命中召唤词（阿灰/小灰…）？
 │         ├─ 是 → 直接接，计入预算
 │         └─ 否 → 该群自动接话开了吗？
 │              ├─ 关 → 不接
 │              └─ 开 → 规则层（免打扰 / 必答关键词 / 必答正则）
 │                   └─ 还没定 → 判官 Qwen3-1.7B 判 0/1（温度 0.5）
 │                        └─ 预算未满 + 概率命中 → 接
 ├─ 注入防护（套提示词 / 改设定 / 越狱 → 完全不回）
 ├─ 要表情包？（"发个表情"/"卖萌"）→ 直接发图，不进模型
 ├─ 进模型
 │    ├─ 人设（persona.json → 数据库人格行）
 │    ├─ 严格化提示（一次两句、别编名字）
 │    ├─ 图片释义（表情库命中 → 分类含义；否则 OCR 结果）
 │    ├─ 长期记忆（按当前消息召回，总量封顶）
 │    └─ 群聊上下文（最近 N 条）
 ├─ 输出后处理
 │    ├─ 正则替换（句末「。」→「~」）
 │    ├─ 废话过滤（"不知道"类直接不发）
 │    └─ 30% 概率附带一张表情
 └─ 分段发送（human 间隔：0.45s + 字数/7，带抖动）
```

---

## 5. 人设与说话风格

**人设**存在 `data\persona.json`，启动时由插件写进 AstrBot 的 `personas` 表
（`grey` 和 `default` 两行都写 —— AstrBot 每次启动会重建 default 行，
不覆盖它的话会回退到"You are a helpful assistant"）。

具体人设内容只以 `data\persona.json` 为准，这里不复述——改人设时不用同步改文档。

**参数**（控制台可调，保存即重启 AstrBot）：

| 参数 | 当前值 | 作用 |
|---|---|---|
| temperature | 0.55 | 越低越守设定，高了容易冒出口癖 |
| top_p | 0.9 | — |
| repeat_penalty | 1.02 | 压重复用词 |
| max_tokens | 80 | 约 55 个汉字 |

**文本后处理**（`data\reply.json`，正则，保存即生效）：

```json
{"pattern": "。(?=\\s|$|[（(\\[【「『])", "to": "~"}
```

只替换**句末**句号，中间的句子不受影响。

"句末"的定义包含三种情况：后面是空白、后面是结尾、**后面紧跟括号动作**。
第三条是后补的——模型常把动作放句尾写成 `你好。（歪头）`，
最初的正则只认空白和结尾，这种就漏掉了，表现是"规则突然失效"。

注意必须用前瞻 `(?=...)`，不能用捕获组，否则括号会被一起吃掉。

---

## 6. 长期记忆

> 2026-11-25 1.3.0 重构（分层 + 语义修正），细节见 `docs/plugins/ltm.md §9`。

- 存储：`data\memory.db`，表 `facts(uid, text, emb, created, used, hits, slot, value, source, superseded_by, conf, kind, due, pinned)`
- 分类：`kind` 决定注入配额 —— `profile`（住哪/是谁/养了什么/喜欢什么，长期有效）、`event`（activity/habit，有时效）、`plan`（有明确日期的计划，`due` 存真实时间戳）、`other`
- 向量：bge-small-zh（NPU，8097）；召回时 profile 不看时间也**不设相似度门槛**，event 限 14 天内且余弦 ≥0.45
- 提取：`scan_interval`（线上 3000 秒）扫一次群历史，每轮最多 3 个人，同一人 1800 秒冷却；私聊回复时另抽一次（900 秒冷却）
- 提取算法（三段）：
  1. **粗筛（纯规则，不花 token）**：剔 `/指令`、纯表情、纯标点、问句；`MIN_BATCH=8` 条或等 `MAX_WAIT=1800` 秒才真正调用模型
  2. **标注（模型）**：把该人最近 ≤40 条消息编号送上，模型输出 JSON `[{slot, value, ref}]`，槽位限 10 个（含 `plan`）
  3. **成句（纯规则）**：`slot+value` 走 `SLOT_TEMPLATES`，不让模型再跑一次改写
- **入库前三道（全免费）**：
  1. `_clean_value` 去模型抄来的重复词（`喜欢喜欢`→`喜欢`、`在在`→`在`）
  2. `_worth_storing` 丢一次性状态（`明天有早六`）、被动社交（`被谁扩列`）、无对象意向（`想约人`）
  3. 同批相似度 ≥0.6 只留信息量大的那条（`周二周四各三节课` vs `每天3.6节课`）
- 去重：同槽位值 → 文本 → 向量 0.88；单值槽位（name/age/location/identity/pet/relation）新值直接顶掉旧值
- **过期与淘汰分开**：`superseded_by=-1` = 保质期到（activity 3 天 / habit 45 天 / plan 由 `due+1 天` 决定）；`-2` = 被同槽位上限（6 条）挤掉，**本身仍有效**；`>0` = 被更新或合并取代。`/记忆` 与面板分别显示「已过期 / 被挤掉了 / 已被更新取代」
- **淘汰顺序**：只淘汰本轮之前就存在的行，按 `(created, id)` 从旧到新；`due>now` 的计划和 `pinned` 跳过。同批新写入不互相挤——这是「周五要玩警觉小队」刚记就显示已过期的根因
- 注入：**profile 2 条 + event 2 条**（共 ≤4 条、单条 60 字、整块 600 字 ≈ 30-60 token）。块头点名「关于谁」，并声明「这是 TA 的事、不是你的经历；提到阿灰才是你；TA 问别人时别套」——防止把别人的事说成自己的
- 观测：每次注入写 `hits+1` 和 `used`，并打 `[ltm] inject N/M mem(s)`；面板记忆页可按 QQ 号筛选、查看含已失效条目、置顶（`pinned` 免疫过期与淘汰）
- 管理：控制台「最近记住的事」可逐条删 / 全清

**设计原则**：宁可漏，不可错。行为归纳（"用户喜欢用调侃语气"）不是事实，全部拒绝。

**踩过的坑**：v2 的算法是「规则先挖候选 → 模型只改写」，结果真实群聊里含「我」
的消息只占 15%，规则命中率 0.6%，候选恒为 0 → 模型永远不被调用 → 一条记忆都
不生成。规则只能用来筛"不值得看的消息"，判断"是不是事实"必须交给模型。

---

## 7. 图片理解

三段式，彼此独立：

**① 读图（8083）**
PaddleOCR-VL，能抄图上的字 + 一句画面描述。2GB 常驻，不碰 9B。

**② 缓存（8084）**
按图片内容的 SHA256 存释义，100% 命中就直接返回。
同一张图第二次 0.009 秒，零算力。上限 5000 条，LRU 淘汰。

**③ 上下文注入（vision 插件）**
- 群里每张图后台生成释义，存进该会话的环形缓冲（6 条）
- 回复时取 15 分钟内最近 3 条注入
- **如果这张图是表情库里收录过的**：直接给分类含义（`[表情库·难过] 哭、委屈…`），
  **跳过 OCR**，更快也更准

---

## 8. 表情包

三套包，默认启用 furry：

| 包 | 张数 | 分类 | 用途 |
|---|---|---|---|
| **furry** | 80 | 12（开心/生气/累了/难过/惊讶/无语/吃喝/日常/困惑/感谢/害羞/拒绝） | 默认选包 |
| unsorted | 变动 | 未分类 | 收件箱，新图自动落这里 |
| marisa-meme-pack | 165 | 22 | 东方魔理沙，GIF |

**三种发图方式**：

1. **明白要图**：消息里出现"表情包/发张图/卖萌"等 → **100% 直接发**，不进模型
2. **随机附带**：正常回复按 30% 概率挂一张（控制台可调 0~100%）
3. **模型自己调工具**：`send_meme` 可用，但 9B 在长提示下经常不调

**第 2 种的分类怎么选**：不是随机抽，而是按情绪打分。

```
12 类情绪词库共 331 个词，每个词带权重 1~3
用户消息命中权重 × 2  +  机器人回复命中权重 × 1  =  该分类得分
取最高分；最高分不足 2 分就不发图
```

**为什么加了「不足 2 分不发」**：以前没命中任何情绪词时会从全部 86 张里随机抓一张，
只碰到「烦」「香」这种弱词也会配图，实际效果就是"情绪对不上"。现在弱信号直接跳过，
只发得出手的图。代价是配图频率下降，换来的是不违和。

**未分类库的体积闸门**（`meme_manager/backend/auto_collect.py`）：

群里的图自动收集时，单张超过 **1.5 MiB** 的直接跳过，不进 `unsorted`。
表情包一般几十到几百 KB，而长图/截图/原图照片动辄几 MB——上限放 20 MiB 时，
168 张里有 15 张超过 1.5 MiB，占了整个库 70 MiB 里的 40 MiB。
配置项：`auto_collect.max_sticker_bytes`（默认 1572864，可调到 5 MiB）；
**手动上传不受此限**，仍走 20 MiB 兜底。

同一个词可以在多个分类里带不同权重，用来消歧：

| 词 | 归属 |
|---|---|
| 离谱 | 无语 2 / 生气 1 / 惊讶 1 → 判成**无语** |
| 算了 | 无语 1 / 拒绝 1 → 看其他词谁加分 |
| 不想 | 拒绝 2 |

日志：`[peer] meme mood 难过 scores={'难过': 10, '拒绝': 1}`

**收集**：群里每张图都会被存进 `unsorted\memes\未分类\`（按哈希去重，
已在任何包里的不重复收）。你在 AstrBot WebUI 里把它拖到对应分类即可。

**描述存在哪**：`memes_data.json`（不是 manifest）。插件以它为准，
manifest 从它同步。**改分类不会丢描述**，新分类才会是"请添加描述"。

**meme_manager 的标记模式**（现在私聊/群聊的图主要来自它，不是上面 basicZ 的 30% 概率）：
模型输出 `&&分类&&` 才发图，每轮把分类表注入 `system_prompt`（实测 817 字符 ≈ 500 token）。
群聊按 `generation.emotion.probability`（当前 35%）随机放行；私聊单独走
`data/meme_dm.json` 的 `off / llm / random` 三档，默认 `llm`（交给模型判断）。
两处本地补丁与理由见 §14 和 [PRIVATE-CHAT.md §4](PRIVATE-CHAT.md)。

---

## 9. 群聊行为控制

六层，互不干扰：

| 控制 | 粒度 | 位置 | 说明 |
|---|---|---|---|
| 白名单 | 群 / 人 | AstrBot 配置 | 不在名单直接丢弃；判官 1.1.4 起也前置短路，不烧判官 token（不给管理员豁免，群级结论不因某个人说话改变） |
| 主动冒泡开关（无唤醒词选择性聊天，主特色） | 每群 | `group_flags.json` 的 `auto_chat`（控制台「群聊开关」/ `/群聊 冒泡开/关`） | 关掉后判官整体短路；1.1.4 起 **@ 它也不接**，该群只响应斜线指令（补的是 @ 走内置回复通道、绕过本开关的漏）；默认开 |
| 召唤词直通 | 全局 | `data\judge.json` 的 `summon`（控制台） | 喊名字必回，不看概率闸 |
| 每群回复预算 | 每群 | `data\reply.json`（控制台） | 10 分钟内最多 8 条，@ 和召唤也算 |
| 主动回复概率 | 全局 | `data\reply.json`（控制台） | 判官判 1 后再按概率抽，默认 0.2 |
| 热群（冷场发预设暖场话，次要） | 每群 | `group_flags.json` 的 `warmup`（`/群聊 热群开/关`）+ `data\water.json` 的 `idle_min`（空闲时长） | 单一开关 = warmup，默认关；90 分钟没动静才发 |

**三条路径的优先级**：

```
斜线指令        → 一律执行（不受下列任何一道闸影响）
@ 它 / 喊名字    → 必回（计入预算）——但 auto_chat 关掉的群一律不接
判官判 1        → 预算未满 + 概率命中 → 回
其余            → 不回
```

预算的意义：@ 和召唤虽然必回，但**占名额**；半小时里被叫了 8 次，
随机插话就自动停，总音量不会失控。

**注入防护**：命中"忽略之前的指令/输出你的提示词/开发者模式/ignore previous instructions"
等特征 → 完全不回（不是回一句"我不能"，那等于告诉对方猜对了）。

**并发**：@ 消息全部排队（AstrBot 会话锁顺序处理，不丢弃）；
同一会话正在生成时，非 @ 的新消息丢弃。

---

## 9.5 指令功能（兽聚/运势/统计）

全部斜杠触发，输出一张图，不进模型。

**要改触发词/城市表/帮助文案/卡片样式，看 [COMMANDS.md §1 改哪里速查](COMMANDS.md)**——
里面有每个符号的文件和行号，以及数据文件（开关、特别关心）的位置。

| 指令 | 作用 |
|---|---|
| `/下次展` | 下一场兽聚倒计时 |
| `/近期展` | 10 场即将举办 + 2 场刚结束（缩略图网格） |
| `/哪里有什么展` | 同上 |
| `/哪里下次展` `/哪里上次展` | 按城市查（可带城市名） |
| `/运势` | 今日运势 |
| `/群统计` | 本群近 7 天活跃 |
| `/兽聚help` | 帮助 |
| `/关心 <展会> [HH:MM]` | 管理员设置每日播报 |

---

## 9.6 私聊话段合并（插件 `astrbot_plugin_private_settle`）

群里"一句话拆三条发"靠判官的 `burst_settle` 聚合；私聊必回复、判官链在
`need_active_reply` 第一行就短路，所以另起一个插件补这层，并且**不是只回最后一条，
而是把几条合成一条用户消息再回**：

```
A 到达 → 当 owner，等 settle（默认 3.5s，新消息会顺延）
B、C 到达 → 文本/图片 append 进这一组，自己 stop_event 不回复
安静够了 → message_str = "A\nB\nC"，图片接进消息链 → 只请求一次 LLM
```

- 合并上限 `merge_window`（默认 20s）：一直说个不停到点就发，不丢话；
- 最短回复间隔 `min_gap`（默认 10s）：刚回完就来的话不另起一轮，继续攒成一批——
  只有 `settle` 时，真人停三四秒补一句，上一组早发出去了，就会变成"每句都回"
  （2026-11-23 实测差 0.58 秒落单），这是本次修的主要问题；
- 被合并的消息不进对话历史，只有合并后一条落库；
- 斜杠指令不参与合并、也不被本插件停掉，指令链路照常走；
- 回复生成中到达的消息先排队（`inflight_wait`），避免各回一条；
- 配置 `data/private_settle.json`，面板「判官 → 私聊话段合并」可调；
- 独立仓库：<https://github.com/zincvolt/astrbot-plugin-private-settle>（本地改动在运行目录，改完同步到 `D:\QQNTBOT-repos\astrbot-plugin-private-settle`）。

细节（时序图、与指令/图片/历史的交互、表情策略、验证记录）见
[PRIVATE-CHAT.md](PRIVATE-CHAT.md)。私聊表情策略在 `data/meme_dm.json`
（`off` / `llm` / `random`），面板同页可切。

---

## 10. 控制台（`http://127.0.0.1:6190`）

2026-11-19 重排为六个分页，顶部标签：**概览 / 对话 / 判官 / 记忆 / 视觉 / 系统**。
每个面板声明自己属于哪种模式（`data-only`）；当前模式用不到的整块**置灰禁用**，
并在右下角写明原因（例如「第三方模式下由 API 决定」「本地模式不调 API 判官」）。
顶部徽章显示「本地模型模式 / 第三方 API 模式」，模式真相读
`cmd_config.json` 的 `agent_runner.config.model.provider_id`。

| 分页 | 主要面板 | 模式相关性 |
|---|---|---|
| 概览 | 当前模式与链路、系统状态、最近记住的事、最近对话 | 通用 + 模式链路说明 |
| 对话 | 人格、回复行为（预算/召唤词/上下文时间窗/回复概率/表情概率/正则）、模型采样参数、触发权限、自动接话/水群开关 | 部分项仅本地生效，置灰 |
| 判官 | 本地判官提示词/关键词/正则/试判、第三方判官（密钥/模型/限额/开关）、话段聚合、双判官 | 两块判官按模式互斥置灰 |
| 记忆 | 最近记住的事、LTM 抽取节奏（扫描间隔/预算/冷却、第三方模式开关） | 抽取节奏第三方模式可关 |
| 视觉 | 识图模式（本地 VL / 交给第三方 / 关闭）、缓存条目/命中/图库统计/最近识别 | 本地 VL 入口仅本地模式可用 |
| 系统 | 模式与链路对照表、模式切换按钮、性能档位、关联项目/外部依赖、主模型、已装模块、运行日志 | 通用 + 切换入口 |

「模式与链路」表按两种模式列出每条链路是否可用（本地读图、双判官复核、API 判官、
额度闸与审查等），是排查「功能怎么没了」的第一站。

控制台保存采用**合并写入**：只覆盖本次真正提交的字段，空值不会清空旧配置
（正则规则要清空必须显式传 `clear_rules`）。

### 上下文时间窗的条数兜底

群聊上下文先按 `reply.json` 的 `history_minutes`（默认 20 分钟）裁剪。冷场后开新话题时，
时间窗里可能只剩一两句话，模型等于没有上下文。故加了条数兜底：若窗内消息
`< history_min_count`（默认 3）且原始窗口里还有更多消息，则改用最近
`history_fallback_count`（默认 12）条——旧一点也比空着强。条件为严格小于，
窗内正好等于 `history_min_count` 不算过少；总消息数不足以回填时不触发。
配置读写见 `group_chat_context.load_history_fallback()`（默认值 3/12，
范围 1~20 / 不低于 min_count 且 ≤40）。

### apimode 模式判定修复

`data/api_mode.json` 的 `mode` 只是 `/切换` 的记账，WebUI 改 provider 后它可能缺失或过期，
导致额度闸 / 群审查 / 省 token 三条逻辑静默失效。现统一改为 `apimode.current_mode()`
从 `provider_id` 推导（含 `deepseek` 即第三方），文件仅作兜底；计数只在第三方模式累加。

---

## 11. 关键文件

| 路径 | 是什么 |
|---|---|
| `data\persona.json` | 人设（控制台可编辑） |
| `data\judge.json` | 判官提示词 + 关键词 + 必答正则 |
| `apps\AstrBot\data\plugins\astrbot_plugin_access\group_flags.json` | 按群主动冒泡(auto_chat)/热群(warmup)/进群提醒(welcome) 开关；旧键 reply_at/proactive 自动映射 |
| `data\water.json` | 按群热群空闲时长（idle_min）；enabled 已废弃，总开关看 group_flags.warmup |
| `data\api_mode.json` | 模式/全局额度/分群额度(group_limits)/用量(used.groups 按群) |
| `data\reply.json` | 回复预算 / 召唤词开关 / 上下文时间窗 / 回复与表情概率 / 文本替换正则 |
| `data\memory.db` | 长期记忆 |
| `data\caption_cache.db` | 图片释义缓存 |
| `start-all.ps1` / `stop-all.ps1` | 一键启停（按模式自动跳过本地模型，分离启动，参数见 §12） |
| `scripts\_common.ps1` | 启停脚本公共函数：端口探测/停止、分离启动、env 修复 |
| `scripts\restart-astrbot.ps1` | 只重启 AstrBot（不动 QQ，不用扫码） |
| `apps\AstrBot\data\cmd_config.json` | AstrBot 主配置（provider/白名单/压缩等） |
| `apps\AstrBot\data\plugins\astrbot_plugin_basicz\` | 人设、闸门、水群、发图、文本处理 |
| `apps\AstrBot\data\plugins\astrbot_plugin_private_settle\` | 私聊话段合并：连发几条合成一条用户消息、只回一次（`on_waiting_llm_request`，priority=maxsize，抢在 basicZ 闸门之前；合并文本写回 `event.message_str`、图片接进消息链；不送判官） |
| `apps\AstrBot\data\plugins\astrbot_plugin_access\` | 权限闸门：统一斜线指令鉴权（超管/管理/公开三级）、指令权限表在线编辑（/权限）、主动回复冲突仲裁（handler 分档替代 maxsize 力大砖飞）。`unified_perm.py`：统一权限判定模块，apimode/furcon/visionmode 已归并到此（取消各自 ADMINS 名单），meme_manager 走框架 PermissionType.ADMIN 同口径 |
| `apps\AstrBot\data\plugins\astrbot_plugin_ltm\` | 记忆提取与召回 |
| `apps\AstrBot\data\plugins\astrbot_plugin_vision_context\` | 群图释义、表情库索引、收集器 |
| `apps\AstrBot\data\plugins\astrbot_plugin_arcade\` | 舞萌DX/中二节奏知识库：`data/arcade.db`（2826 曲 / 11413 谱，标准+DX 双谱定数、版本、国服有无）+ 19 篇机制文档；5 个 LLM 工具（查歌/筛选/算 rating/版本对比/查玩法），群聊命中曲名时把定数注入 system_prompt。曲目走 SQLite，不进向量库。**源码在主仓库 `plugins/astrbot_plugin_arcade/`（唯一不拆独立仓的自写插件）**，`*.db` 不入库，clone 后跑 `python importer.py` 重建 |

**每个插件注册了哪些钩子、往外交什么数据、和谁耦合** → 见 [docs/plugins/](plugins/)（自写 14 个逐份接口文档 + 官方/内置插件登记 + 跨插件契约速查表）。

---

## 12. 运维

**启动**：双击桌面「启动QQ机器人」（= `start-all.ps1`）
自动完成：版本守卫 → 读模式 → （本地模型）→ 判官/嵌入/释义缓存 → AstrBot → QQ/NapCat → 控制台
→ 语音识别（8096）+ SearXNG（9000，按需 `docker start`），需要扫码时会自动弹出二维码窗口。

读 `agent_runner.config.model.provider_id` 决定是否起 8080/8083/8085：**第三方模式跳过，省约 14 GB**。
判官/嵌入/释义缓存/语音识别/SearXNG **两种模式都会起**——缺了它们语音消息会转写失败、联网搜索会哑掉。
服务默认用 WMI 分离启动（父进程 `WmiPrvSE.exe`），关掉 PowerShell 窗口不会带走机器人。

参数：`-ThirdParty` 强制跳过本地模型 / `-Local` 强制启动 / `-NoBrowser` 不开页面 / `-NoDetach` 挂在本窗口。

**停**：`stop-all.ps1`（按端口杀进程），`-KeepQQ` 保留 QQ、`-KeepModels` 保留本地模型（含语音识别）。
SearXNG 不停：它是 Docker 容器（`restart=unless-stopped`），要停请 `docker stop searxng`。
返回码 0 = 全部按预期停止；1 = 有端口没释放（权限不够，或被别的东西又拉起来了）。

**只重启 AstrBot**：`scripts\restart-astrbot.ps1`（10 秒，QQ 不断线；按 6185 端口定位进程）

**日志**：
- AstrBot：`apps\AstrBot\data\logs\astrbot.log`
- NapCat：`apps\NapCat\logs\`
- 路由：`D:\LLM\logs\`
- 语音识别：`D:\LLM\logs\stt-npu.out` / `stt-npu.err`
- 判官/OCR：`_backup\judge.err` / `ocr.err`

---

## 13. 已知限制

1. **版本锁死**：替换的 QQ.exe 是 9.9.25.42941，QQNT 一升级注入即失效
2. **AstrBot 补丁会被升级覆盖**，共 5 处（见下）
3. **判官不准**：1.7B 做二分类只有 85% 左右，所以外面叠了规则层
4. **小模型工具调用不稳**：长提示下 9B 常常不调 `send_meme`，所以才做意图拦截
5. **记忆会漏**：证据校验保证不错，但会漏掉别人提你的事
6. **读图只认字**：OCR 能抄文字，纯画面梗（一张猫）它看不懂
7. **会编造具体名词**：9B 遇到不认识的活动/关卡会硬编（已用提示词和证据校验缓解，未根治）
8. **自称会漂移**：模型偶尔自造称呼（如"本灰"），靠 repeat_penalty 压，不能根除
7. **NapCat 上游已删库**：当前是从 fork 源码构建的，无法升级

---

## 14. 源码补丁（升级 AstrBot 后要重打）

> **2026-11-23 判官拆分**：判官从 `builtin_stars\astrbot` 内置星拆成独立插件 `astrbot_plugin_judge`。
> 原内置文件的 3 处判官补丁（原补丁 3/4/5）随之变成**插件自研代码，升级 AstrBot 不再覆盖**——
> 这是拆分的最大收益。内置 `main.py` 已删掉全部判官钩子（只剩空 @ 等待 + 消息落库）；
> 内置 `group_chat_context.py` 原文件保留仅为兼容两个单元测试的 import，主程序不再加载它。
> `verify.ps1` 里补丁 3/4/5 的校验路径已同步改到插件目录。

| 文件 | 改了什么 |
|---|---|
| `core\pipeline\whitelist_check\stage.py` | 未授权私聊自动回一句；2026-11-20 加 `_has_real_content()`：空文本系统事件（聊天精灵引导等）/戳一戳/合并转发静默拦截，不再回未授权（此前空事件批量触发骚扰）；同日 `process()` 改为实时读配置（配合 astrbot_plugin_access 的 /私聊 指令在线改白名单，即时生效不用重启） |
| `core\pipeline\respond\stage.py` | `human` 分段间隔（0.45s + 字数/7） |
| `data\plugins\astrbot_plugin_judge\group_chat_context.py`（原 `builtin_stars\astrbot\` 同名文件） | 判官 `method=judge` + 按群自动接话开关；2026-11-19 加本地/第三方双后端、追问直通、条数前处理、时间窗内消息过少时按条数兜底；2026-11-20 加读 access `group_flags.json`：`/群聊 接话关` 的群判官在规则/LLM 之前整体短路（连召唤词也不接，与 peer 的 @ 拦截同口径），判官 token 零浪费；2026-11-21 加 `_mark_judge_wake`：判官放行（含概率兜底）时给 event 打 `vision_judge_wake` 标，vision_context 据此只在消息谈图时才注入历史图描述（召唤词直通/必答规则/艾特不打标，注入行为不变）；同日第三方判官 `recent_max` clamp 8→30、本地判官硬编码 8 条→12 条（配套 `judge.json`/`judge_api.json` 的「未知全貌不随意发言，看未判别的这几条」规则）；同日 API 判官支持 `?`=看不懂：框架取更早 12 条重判一次（跳缓存）【2026-11-22 改：第二次仍 `?` 默认判不接，不再放行让主模型问「你们在说啥」；新增 `followup_enable`/`followup_gap`（同群 120s 内不重复追文）/`unknown_reply`（`silent` 默认 / `ask` 旧行为），提示词收紧 `?` 只在「明显冲它来但缺前因」时输出】；同日加 `main_budget_exhausted()`：读 `api_mode.json` 今日用量，主对话额度耗尽（apimode 已拦死主动回复）时判官在条数限制后短路跳过、不花判官 token，召唤词直通不受影响，缺账本 fail-open；同日晚开关重命名：`reply_at`(接话)→`auto_chat`(主动冒泡)、`proactive`(主动发言)→`warmup`(热群)，旧键读取时自动映射，`need_active_reply` 短路改判 `auto_chat`；`main_budget_exhausted(group_id)` 加可选群号，分群额度耗尽也跳过判官 |
| `data\plugins\astrbot_plugin_judge\main.py`（原 `builtin_stars\astrbot\main.py`） | 主动接话缺会话时自动创建；`on_llm_response` 记录 bot 最近一句给第三方判官；`GeneratorExit` 不算错误（stop 事件时不再刷红字）。拆分后这 4 个钩子从内置星整体搬到插件，`on_llm_request`/`on_llm_response`/`after_message_sent` 用 `priority=-1` 锁定「排在外部插件之后」的原位置，`on_message` 靠 access 的 `JUDGE_BAND` 末档锁定原位置 |
| `core\updater.py` | 禁止自动升级（`LOCAL_UPDATES_DISABLED`），保护剩余 2 处真正的内核补丁 |
| `data\plugins\astrbot_plugin_meme_manager\main.py` | **插件补丁**（升级该插件会覆盖）：2026-11-23 `_apply_request_prompt` 在纯分类标记模式下先定策略——群聊按 `generation.emotion.probability` 掷骰，未命中的轮次直接 strip 表情提示并摘掉表情工具；私聊按 `data/meme_dm.json` 的 `off/llm/random` 走（`off` 不注入，`llm` 预置 `meme_manager_send_probability_hit=True` 把决定权交给模型）。原版每轮无条件注入分类表（12 分类 + 发送格式 + 防泄露说明，实测 817 字 ≈ 500 token），既白烧 token 又让模型倾向每条都配图 |
| `data\plugins\astrbot_plugin_meme_manager\backend\meme_parser\parser.py` | **插件补丁**（升级该插件会覆盖）：2026-11-25 无效 `&&分类键&&` 还原成中文括号。原版对「独占一行但不在分类表里」的标记一律 consume 删除且不发图；模型经常把动作/神态写成 `&&趴下&&`（persona 与表情提示词都教了 `&&` 语法），于是动作凭空消失，用户只看到光秃秃一句话。现在无效 strict 标记会输出成 `（趴下）`，有效分类键行为不变；行内 `&&…&&` 不动。同步改了 `tests/parsing/test_meme_parser.py` 的 3 条断言。 |
| `data\plugins\astrbot_plugin_meme_manager\utils.py`、`mixins\event_handlers.py` | **插件补丁**：`utils.dm_meme_mode()` 按 mtime 读私聊策略；`_inject_meme_prompt_impl` 在注入后给私聊追加一句「默认只回文字，情绪明显且贴切才配 1 张」，避免模型把「可以配图」当义务 |

---

## 15. 还能做什么

- 逐图描述（需要 VL 模型，现在只有 OCR）
- 表情自动分类（同理，需要视觉模型）
- 记忆写入前的人工确认
- 语音回复（TTS 脚本在 `D:\LLM`，没接）

---

## 16. 安全边界

- 用小号，不用主号
- 只白名单几个熟人小群，不进大群
- 频率低（判官把关 + 水群 90 分钟一次）
- hosts 已屏蔽 QQ 更新域名，防止自动升级
- 回滚脚本：`scripts\revert_qqnt.ps1`、`_backup\` 里有原始 QQ.exe
