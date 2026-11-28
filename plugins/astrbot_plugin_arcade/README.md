# astrbot-plugin-arcade

舞萌DX / 中二节奏知识库插件（AstrBot）。让机器人在群聊里像个真正在打街机的人：
报得出定数、说得出某首歌哪个版本加的、算得了 rating、讲得清白谱怎么解锁。

属于 [整套 QQ 机器人方案](https://github.com/zincvolt/QQNTbotBUTafter261101) 的一个插件。

## 数据规模

| 游戏 | 曲目 | 谱面 | 覆盖 |
|---|---|---|---|
| 舞萌DX（maimai DX） | 1360 | 5558 | 2012 旧框体 ~ 2026 MAGiCAL，标准谱 + DX 谱 |
| 中二节奏（CHUNITHM） | 1466 | 5855 | 2015 初代 ~ 2026 X-VERSE-X，含 ULTIMA / WORLD'S END |

每张谱面带：定数、显示等级、谱师、物量（tap/hold/slide/touch/break 或 air/flick）、
所属版本。曲目带：分类、BPM、版本、国服曲库是否有。

## 工具

| 工具 | 用途 |
|---|---|
| `arcade_song(query, game)` | 查曲目：五档定数、谱师、版本、分类、国服有无。支持俗称「潘多拉」「白潘」「系」 |
| `arcade_filter(...)` | 按版本/分类/难度/定数区间筛曲 |
| `arcade_rating(game, entries)` | 单谱或多谱 rating 试算 |
| `arcade_version(game, version, compare)` | 版本列表、某版本曲目、两版本差异 |
| `arcade_lore(query, game)` | 玩法、rating 公式、解禁、角色、版本史、黑话 |

## 指令

```
/查歌 <曲名>              别名 /定数 /搜歌 /mm /ch
/rating 14.9 100.5        舞萌单谱试算（定数 + 达成率）
/rating ch 14.5 1007500   中二单谱试算（定数 + 分数）
/音游帮助
```

## 被动注入

群聊消息里出现曲名时，自动把该曲定数塞进 `system_prompt`（不落历史、上限 220 字）。
小模型很少主动调工具，这条才是日常真正生效的路径。

匹配是**反向**的：判断「曲名是不是这句话的子串」，而不是拿整句去搜。
中文没有空格，「潘多拉多少定数」整句当查询词是搜不到的。

## 为什么曲目不走向量检索

2800 首专有名词（日文假名、英文大小写、罗马字），embedding 经常把
「PANDORA PARADOXXX」召回到隔壁「PANDORA」开头的曲子；而且每次检索都要
占 token。这里用 SQLite + 归一化/别名/前缀/编辑距离四级打分，结果确定、毫秒级。

叙述性知识（19 篇文档）才进 `docs` 表做关键词检索。

## 自行构建数据库

仓库不含 `data/arcade.db`（生成物，约 2.7MB），clone 后需要重建：

```bash
# 1. 抓曲库（LXNS 公开接口，无需 token）
curl -s "https://maimai.lxns.net/api/v0/maimai/song/list?notes=true"   -o raw/mm.json
curl -s "https://maimai.lxns.net/api/v0/chunithm/song/list?notes=true" -o raw/ch.json
curl -s "https://www.diving-fish.com/api/maimaidxprober/music_data"    -o raw/df.json

# 2. 导入（会删库重建） + 灌知识文档
python importer.py --raw ./raw
python seed_docs.py
```

`seed_docs.py` 必须最后跑，它会清空 `docs` 表。

## 公式（和代码一致）

**舞萌**
```
单谱 rating = floor(定数 × min(达成率,100.5) / 100 × 评级系数)
```
系数 SSS+ 22.4 / SSS 21.6 / SS+ 21.1 / SS 20.8 / S+ 20.3 / S 20.0 / AAA 16.8 / AA 13.6 …
总 rating = Best35（旧版本）+ Best15（当前版本）。

**中二**
```
单谱 rating = 定数 + 补正
```
锚点：SSS+(1,009,000) +2.15 / SSS(1,007,500) +2.0 / SS+(1,005,000) +1.5 /
SS(1,000,000) +1.0 / S(975,000) 0 / AA(925,000) -3.0 / A(900,000) -5.0，区间线性插值。
总 rating（VERSE 起）= (Best30 + New20) ÷ 50。

## 版本号映射

LXNS 的 `version` 是批次号，两套编码不同：

- **舞萌**：`10000~19999` 旧框体，`20000` 起 DX。PLUS 版只有 BUDDiES(24500)、
  PRiSM(25500) 单独拆段，其余并进主段，所以按主段映射。
- **中二**：`10000~15500` 国服引进前的老版本，`20000` 起是华立年份批次
  （2022 / 2024 / 2025 / 2026 / 2027），`24000` = 中二节奏 2027。

映射表在 `importer.py` 的 `MAIMAI_BATCH` / `CHUNITHM_BATCH`。

## 已知限制

1. 定数是 2026-11 的快照，版本更新会重评。
2. 国服年份是「滞后一年」估算，`has_cn`（水鱼曲库比对）才是硬证据。
3. 别名只收了几十个高置信度俗称，冷门曲的中文译名可能搜不到。
4. 角色资料只写了主要角色和区域机制，没有逐版本区域曲对应表。
5. WORLD'S END 没有常规定数，不要拿它比难度。

## License

AGPL-3.0，与同系列插件一致。
