# astrbot_plugin_judge — 与其他插件的接口
> 源码：`apps/AstrBot/data/plugins/astrbot_plugin_judge/`（`main.py` + `group_chat_context.py`）
> 版本：1.0.0（metadata.yaml）  分类：自写
> 2026-11-23 从 AstrBot 内置星 `astrbot` 拆出，行为逐行不变（见 §8）。

## 1. 职责一句话
判官（群聊选择性接话）：群里每句话先过一遍 1.7B 本地判官或第三方 API，决定要不要开口；配套话段聚合、在途硬锁、看不懂追文、额度短路。私聊整条链短路（`need_active_reply` 第一行 `message_type != GROUP → False`），私聊的等待由 `private_settle` 负责。

## 2. 注册的钩子

| 钩子 | 优先级 | 触发时机 | 实际行为 |
|---|---|---|---|
| `@filter.event_message_type(GROUP_MESSAGE, priority=maxsize-2)` `on_message`（`main.py:65`） | 运行时被 access 重排到 `JUDGE_BAND = maxsize-101`（`access/main.py:48`），**排在 repeat/basicz 等所有纯监听之后** | 每条群消息 | 判 `need_active_reply`；`group_icl_enable` 时记群上下文；判接则 `set_extra("_judge_inflight_owned", True)` 并 `yield event.request_llm(...)` 主动回复（缺会话自动建），`GeneratorExit` 静默（`main.py:151`） |
| `@filter.on_llm_response(priority=-1)` `note_llm_response`（`main.py:164`） | `-1`（锁定在外部插件默认 0 之后） | 拿到回复 | 调 `note_bot_reply` 记 bot 最近一句（第三方判官判断"你不是猫吗怎么汪汪叫"） |
| `@filter.on_llm_request(priority=-1)` `decorate_llm_req`（`main.py:181`） | `-1` | LLM 请求组装前 | 调 `on_req_llm`：在途硬锁（正在回复时连 @/唤醒也 stop_event，"追文 `unknown_reply=ask`" 时注入提示） |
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
全部运行时状态在 `GroupChatContext` 一个实例里（`group_chat_context.py:714-746`）：`_burst` 话段、`_inflight_until` 在途锁、`_cool_until` 冷却、`_last_bot` 最近发言、`_all_records` 追文缓冲、`_judge_usage` 额度。重启 AstrBot 即清零（不持久化）。用量 `used` 唯一落盘项。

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
