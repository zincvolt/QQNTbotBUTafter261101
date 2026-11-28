# astrbot_plugin_judge — 与其他插件的接口
> 源码：`apps/AstrBot/data/plugins/astrbot_plugin_judge/`（`main.py` + `group_chat_context.py`）
> 版本：1.1.4（metadata.yaml）  分类：自写
> 2026-11-23 从 AstrBot 内置星 `astrbot` 拆出，行为逐行不变（见 §8）。
> 2026-11-24 1.1.1：判官改用连续对话时间线（含它自己的发言）+ 人格自动注入，本地/第三方两条链路都读时间线，面板可调项补齐（见 §10）。
> 2026-11-25 1.1.2：主模型也注入同一段群聊（临时上下文，不落历史），修「判官看得懂、阿灰却拿几小时前的话题硬答」。
> 2026-11-28 1.1.4：门口两道闸——白名单前置短路（不在名单的群一条都不判）、接话关掉的群连 @ 也不接（只留斜线指令），见 §11。

## 1. 职责一句话
判官（群聊选择性接话）：群里每句话先过一遍 1.7B 本地判官或第三方 API，决定要不要开口；配套话段聚合、在途硬锁、看不懂追文、额度短路。私聊整条链短路（`need_active_reply` 第一行 `message_type != GROUP → False`），私聊的等待由 `private_settle` 负责。

## 2. 注册的钩子

| 钩子 | 优先级 | 触发时机 | 实际行为 |
|---|---|---|---|
| `@filter.event_message_type(GROUP_MESSAGE, priority=maxsize-2)` `on_message`（`main.py:65`） | 运行时被 access 重排到 `JUDGE_BAND = maxsize-101`（`access/main.py:48`），**排在 repeat/basicz 等所有纯监听之后** | 每条群消息 | 先 `group_allowed` 过白名单（不在名单直接 `return`，连时间线都不记）；再 `record_timeline` 记判官时间线（不看 `group_icl_enable`）；判 `need_active_reply`；`group_icl_enable` 时另记群上下文；判接则 `set_extra("_judge_inflight_owned", True)` 并 `yield event.request_llm(...)` 主动回复（缺会话自动建），`GeneratorExit` 静默（`main.py:151`） |
| `@filter.on_llm_response(priority=-1)` `note_llm_response`（`main.py:164`） | `-1`（锁定在外部插件默认 0 之后） | 拿到回复 | 调 `note_bot_reply` 记 bot 最近一句，并把这句话写进判官时间线（判官才知道自己说过什么） |
| `@filter.on_llm_request(priority=-1)` `decorate_llm_req`（`main.py:181`） | `-1` | LLM 请求组装前 | 调 `on_req_llm`：接话关掉的群（access「主动冒泡」）里 @/唤醒也 `stop_event`，只放行斜线指令；在途硬锁（正在回复时连 @/唤醒也 stop_event）；"追文 `unknown_reply=ask`" 时注入提示 |
| `@filter.after_message_sent(priority=-1)` `after_message_sent`（`main.py:192`） | `-1` | 消息真正发完后（分段发完） | 调 `note_message_sent` 释放在途锁 + 冷却起算；读 `_clean_group_context_session`（当前无设置方，恒 False，分支为历史遗留） |

无斜线指令：只有 `DECLARED_BEHAVIOR`（`main.py:31`），不进权限表。副作用：`stop_event` = 有（`on_req_llm` 在途硬锁）；改 prompt = 有（`on_req_llm` 追加 `req.extra_user_content_parts`）；发消息 = 通过 `yield request_llm` 走框架主动回复通道；写历史 = `handle_message` 写内存环形缓冲（非 `message_history_manager`）。

## 3. 输入（别人给它什么）

**事件字段**：`event.message_str`（判定文本）、`event.get_message_type()`（非群聊直接 False，`group_chat_context.py:849`）、`event.is_at_or_wake_command`（@/唤醒直通不判，`851`）、`event.get_group_id()` / `event.unified_msg_origin`（分组状态键）、`event.get_messages()`（Plain/Image/Json 才触发，`main.py:70-74`）。

**`event.get_extra` 键**：`handlers_parsed_params`（`main.py:89`，指令已匹配则不记群上下文）、`_judge_inflight_owned`（本插件写，`main.py:85` 供 `after_message_sent` 判断释放权）、`_clean_group_context_session`（读，无设置方）、`judge_unknown` / `_judge_unknown_hinted`（`on_req_llm` 写读，`group_chat_context.py:1875`）。

**读的配置文件**（mtime 缓存）：
- `data/judge.json`（`load_judge_config`，`group_chat_context.py:399`）：本地判官 prompt、summon、规则。
- `data/judge_api.json`（`load_judge_api_config`，`460`）：第三方判官配置 + 话段聚合 `burst_settle/burst_gap/followup_*` + `used` 用量账本。
- `data/api_mode.json`（`main_budget_exhausted`，`639`）：主对话今日用量，额度耗尽短路判官（召唤词不受影响），缺账本 fail-open。
- `apps/AstrBot/data/cmd_config.json`（`current_provider_id`，`600`）：判本地/第三方模式（`provider_id` 含 `deepseek`）。
- `data/reply.json`（`load_reply_chance`，`274`）：判官说"接"后的第二道概率闸。
- `data/autoreply.json`（`load_autoreply_config`，`371`）：按群关自动接话。
- `astrbot_plugin_access/group_flags.json`（`load_group_flags`，`234`）：`/群聊 冒泡关` 整体短路判官（连召唤词也不接）。
- `cmd_config` 的 `provider_ltm_settings`（`cfg()`，`755`）：`active_reply.enable/method/possibility_reply/whitelist`、`group_icl_enable`、`image_caption`。

**数据库表 / 外部服务**：无自有表。判官判定走 HTTP（本地 8080 或第三方 API），图片描述经 `context.get_provider_by_id` / `get_using_provider_async`（`794-796`）。

## 4. 输出（别人拿它做什么）

| 产出 | 形态 | 消费方 |
|---|---|---|
| `vision_judge_wake=True` extra（`_mark_judge_wake`，`810`） | 判官放行时打标 | `vision_context`：只在消息谈图时注入历史图描述，召唤词/必答/@ 不打标 |
| `judge_unknown` extra | `ask` 模式下打标 | 本插件 `on_req_llm` 注入"看不懂就问"提示 |
| 主动回复 `request_llm` | yield 给框架 | AstrBot 主模型（8080 / 第三方），不经过判官二次判定 |
| `api_mode.json` 里的判官 `used` 用量 | 落盘 | apimode `/判官 状态`、dashboard |
| 群上下文内存缓冲（`raw_records`/`_all_records`） | 仅内存 | 本插件自己 `on_req_llm` 注入历史；重启清空 |
| 判官时间线 `_timeline`（群消息 + 它自己的发言，每群 60 条） | 仅内存 | 判官 `{recent}`、追文、`_burst_text`；同时用于把它的发言插回主模型注入块 |

## 5. 与其他插件的接口

| 对象 | 关系 | 细节 |
|---|---|---|
| `access` | 分档仲裁（依赖） | access 的 `JUDGE_BAND`（`access/main.py:48,355`）把判官 `on_message` 固定在纯监听之后；依赖 access 读同一份 `group_flags.json` |
| `repeat` / `basicz` | 顺序 | 判官必须在它们之后：复读命中 `stop_event` 时不该再主动回复（拆分后靠 `JUDGE_BAND` 保证，见 §8） |
| `vision_context` | extra 键契约 | `vision_judge_wake` 只由判官放行时置位（`810,877,890`） |
| `apimode` | 文件耦合 | 判官读 `api_mode.json`/`cmd_config.json` 判模式与额度；写回 `judge_api.json` 的 `used` |
| `private_settle` | 无直接调用 | 私聊判官第一行就短路（`849`），私聊等待是另一条独立链 |
| `basicz` | 同钩子不同阶段 | 判官 `on_llm_request(priority=-1)` 在途硬锁；basicz gate 在 `on_waiting_llm_request`（更早阶段），两条链 |

## 6. 配置与面板

面板「判官」页（dashboard 6190）读写 `judge.json` / `judge_api.json`；`data/judge_api.json` 是话段聚合与追文调参入口（`burst_settle` 默认 3.5s、`followup_gap`、`unknown_reply=silent|ask`）。两套后端配置互不干扰：本地用 `judge.json` + 8082，第三方用 `judge_api.json` + API，按主模型 provider 自动切换，见 [THIRD-PARTY-API.md §14](../THIRD-PARTY-API.md)。

## 7. 状态与生命周期
全部运行时状态在 `GroupChatContext` 一个实例里（`group_chat_context.py`）：`_burst` 话段、`_inflight_until` 在途锁、`_cool_until` 冷却、`_last_bot` 最近发言、`_all_records` 追文缓冲、`_timeline` 判官时间线、`_judge_usage` 额度。重启 AstrBot 即清零（不持久化）。用量 `used` 唯一落盘项。

## 8. 拆分出处与行为不变保证
2026-11-23 从内置星拆出。为逐行等价做了三处对齐：
1. **判定核心** `group_chat_context.py` 拆分时与内置文件**逐字节一致**（diff 验证）；1.0.1 只改了读图 provider 查找一处（见 §9），判定逻辑未动。
2. **4 个钩子的函数体**照搬内置 `main.py`，只换实例化来源；`on_llm_request/response/after_message_sent` 用 `priority=-1` 锁定原"外部插件之后"位置。
3. **`on_message` 顺序**改用 access 的 `JUDGE_BAND` 末档锁定，替代原"内置星最后加载"的隐式顺序（更稳健，不依赖加载顺序）。

验证：venv `py_compile` 通过；运行期 `import data.plugins.astrbot_plugin_judge.main` 成功且 4 钩子齐全；重启后 access 分档 43 handlers（判官一减一增，无重复/丢失），无 ERROR/WARNING，6185 健康。拆分前补丁历史见 [PROJECT.md §14](../PROJECT.md)。

## 9. 1.0.1 修复：读图 provider 不再刷 WARN
`get_image_caption` 原用 `context.get_provider_by_id(id)`：该接口对「配置里写了 id 但 provider 没启用」会打 `WARN: Provider xxx was not found`，而 `provider_ltm_settings.image_caption_provider_id` 指向本地 VL（`vl-ocr`），第三方模式下它是停用的 → 判官每遇到一张图就一条 WARN + 一条 `获取图片描述失败` ERROR。

现改为 `_find_enabled_provider()`（`group_chat_context.py:787`）：只在 `context.get_all_providers()`（框架里只装启用中的 provider）里按 id 静默查找，取不到就返回空串按「没有描述」降级，`_format_message` 降级成 `[Image]` 而不是 `[Image: ]`。

> 附：日志里那两条每次请求都出现的高频 WARN（`Provider local-llama was not found` + `Fallback chat provider local-llama not found, skip`）**不是判官打的**，是 apimode 把 `fallback_provider_ids` 写死成已停用的 provider 导致，已在 apimode 1.1.4 修正（见 [apimode.md](apimode.md)）。判官只是主动接话会触发 LLM 请求，所以看起来像它在报。

## 10. 1.1.1：连续时间线 + 人格注入

**问题**：判官的 `{recent}` 原来读 `raw_records`——那是「还没喂给主模型」的队列（`handle_message` 写入，`on_req_llm` 喂完即清空），而 `handle_message` 又只在 `group_icl_enable=True` 时才被调用。线上该开关是关的，所以判官长期只拿到「新消息 + 它刚说一句」，没有任何上下文；即便开关打开，队列也会在每次回复后被切断，剩下半截看起来全是在接它的话。

**改法**：
1. `_timeline`：判官专用连续时间线（每群 60 条，(时间戳, `[昵称/时间]: 内容`, 是否它自己说的)）。`record_timeline()` 在 `main.py on_message` 里**无条件**调用（不看 `group_icl_enable`，斜线指令不入），`note_bot_reply` 把它自己的发言按同一格式追加。
2. `_judge_api` 的 `{recent}` 改读时间线，行内保留 `昵称:`（之前 `_record_text` 会把昵称剥掉，判官分不清谁在跟谁说话）；当前这条会被剔除，避免和 `{message}` 重复。
3. 追文 `_earlier_context`、`_burst_text`（「过短」判断）也改用时间线；后者跳过它自己的长句，否则合并长度会被自己的话撑开。
4. 主模型注入块：`on_req_llm` 把它自己的发言按时间戳插回 `records_to_inject`（之前只有别人的话，模型看到的是「自己说完就断」的片段）。注意该块本身仍受 `group_icl_enable` 控制。
5. **人格自动注入**：`load_persona_text()` 只读 `data/persona.json`（唯一真相，不内置默认值）；`{persona}` 占位符会被替换，用户自定义提示词没留占位符时自动前置 `角色设定：…`。配置项 `persona_inject`（默认 true）、`persona_max_chars`（默认 400，0=整份）。
6. **提示词改成多人对话判据**：明确「拿不准回 0、别抢话」「以它名字开头的是它自己说的」「别人之间互相 @/借东西/约时间，即使紧跟它后面 → 0」。用 7 条真实场景对照过 4 种写法，这一版 7/7（其余版本都栽在「毓厸找人借号被判成在跟阿灰说」）。
7. **本地判官（8082）也改读时间线**：原先同样读空的 `raw_records`，切回本地模式就等于盲判。现用 `judge.json.recent_max`（默认 12）取时间线，每行截断 200 字；人格注入仍只作用于第三方判官。
8. **面板可调项补齐**（「判官 → 第三方判官」）：`recent_max`（判官视野条数，1–30）、`recent_chars`（每行截断，20–400）、`persona_inject`（开关）、`persona_max_chars`（0–2000，0=整份）、`include_last_bot`（是否把「它刚说」放进提示词）、`context_inject`（同一段群聊是否也注入主模型）。读写都走 `/api/judge/api`，保存后下一条群消息生效，无需重启。
9. **主模型上下文注入（1.1.2 补，1.1.3 改位置）**：判官看得懂群聊之后，反而暴露了主模型是瞎的——它只有「点名它的那几句」+ 自己的会话历史，判官一放行，它就拿几小时前的话题硬答（体感：在回答几百年前的事）。现在 `on_req_llm` 把同一条时间线（最近 `recent_max` 条，含它自己说过的话）追加到 **`req.system_prompt` 末尾**：位置上是「背景」而不是「当前消息的一部分」，工具调用循环里 system 只构造一次、不会被每轮重复拼进 user content；system 消息不写进会话历史。也不与 `group_icl_enable` 的内置注入重复（检测到 `_group_context_record_id` 就跳过）。开关 `context_inject` 默认 true。1.1.3 起未注入时会打一行原因（时间线为空 / 开关关闭 / 内置注入接管 / 斜线指令），@ 和引用场景排查用。

**代价**：判官每次调用从 ~205 tokens 涨到 ~620（人格 300 字 + 最多 12 行上下文）。线上 `daily_limit` 已同步从 50000 提到 200000；若日调用超 ~300 次会碰上限，可降 `persona_max_chars` 或 `recent_max`。

**验证**：`_backup/test_judge_timeline.py`（28 项，venv 直跑，不打 API）：昵称保留、含自身发言、不重复当前条、时间顺序、burst 不含自身长句、人格替换/自动前置/关闭无残渣、追文可取更早消息、本地判官走时间线不落空队列、主模型注入块含自身发言且不重复当前条、同一事件只注入一次、`context_inject` 关掉后不注入、注入写在 system prompt 且人设正文仍在最前。`_backup/test_judge_final.py`（7 项，真实 API）：借号/点名/自言自语/追问/闲聊/复读全部判对。

## 11. 1.1.4：门口两道闸（白名单前置 + 接话关只剩指令）

**背景**：判官挂在 `on_message`，比 AstrBot 的 `whitelist_check` stage 早，于是"群不在白名单"这件事它根本不知道。后果有两个：

1. **白烧 token**：`whitelist_check` 把群友的消息 `stop_event` 掉，那些消息永远发不出去，判官却照判不误。2026-11-28 实测 `judge_api.json` 的 `used` 一天 2.7 万 tokens **全记在群 252196118**，其中大半是这种空判。
2. **看起来"只回主人"**：`admins_id` 里的人被 `waking_check` 设成 `role=admin`，再由 `wl_ignore_admin_on_group=True` 放行，所以只有管理员能过白名单、被接话；普通群友连 `[At:机器人]` 都被拦。

**改法**：

- `group_allowed(event)`（`group_chat_context.py:951`）：与 `whitelist_check.stage` 同口径——白名单关 / 名单空 / 群或会话在名单里 → 放行。**不给管理员豁免**：群级结论不因某一个人说话而改变。
- `main.py on_message` 最前面调它，不通过就 `return`，连 `record_timeline` 都不记。
- `need_active_reply` 第一行再调一次（防别的入口绕过 `on_message`）。
- `chat_enabled(event)`（`990`）：access「主动冒泡」总闸，`group_flags.json` 里 `auto_chat=False` → 该群关接话；群没配置过按开处理。
- `on_req_llm` 新增一道闸：`chat_enabled` 为假时，非斜线指令的消息 `stop_event`。**这是补 @ 的漏**——@ 走 AstrBot 内置回复通道，不经过 `need_active_reply`，以前那个开关只管得住主动接话，管不住 @，于是"群里明明关了接话，管理员一喊还是会聊"。
- 指令判定：`handlers_parsed_params` 有值，或首字符是 `/` `/／`（全角也认）。指令不进 LLM，本来就碰不到这道闸，加判定只是双保险。

**行为变化（要知道）**：某个群把「主动冒泡」关掉之后，**@ 它也不回**了，只响应斜线指令。这是按开关名字该有的语义；以前是"关了还能 @ 聊"。

**验证**：`_backup/test_judge_gate.py`（14 项，venv 直跑，不打 API）——白名单四种口径、管理员不豁免、私聊不受影响、`chat_enabled` 三态、不在名单时 `need_active_reply` 直接 False、接话关 + @ → `stop_event`、接话关 + `/reset` → 放行、全角 `/` 放行、`@前缀+指令` 不误拦、接话开 + @ 不受影响。
