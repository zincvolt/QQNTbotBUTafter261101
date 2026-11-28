# arcade — 舞萌DX / 中二节奏 知识库

> 版本：1.0.0（metadata.yaml）  分类：自写
> 2026-11-29 新建。2826 首曲目、11413 张谱面、19 篇机制文档。

## 1. 它解决什么

群里聊舞萌/中二时，模型原来只能靠训练数据瞎猜定数，经常把 14.9 说成 15.2。
现在三件事分开做：

| 问题 | 走什么 | 为什么 |
|---|---|---|
| 某首歌多少定数、什么版本、有没有白谱 | **SQLite 结构化查询** | 2800 个专有名词，向量检索会串歌 |
| rating 怎么算、白谱怎么解锁、ULTIMA 是什么 | **文档检索**（`docs` 表） | 叙述性知识，关键词打分足够 |
| 群聊随口提一句「潘多拉多少定数」 | **被动注入** | 小模型不会主动调工具 |

**刻意没把曲库灌进 AstrBot 向量知识库**：2800 首全量 embedding 要跑很久，
检索还经常把「PANDORA PARADOXXX」召回到隔壁「PANDORA」开头的曲；
而且每次检索都要占 token。结构化查询是毫秒级、结果确定。

## 2. 数据来源

| 来源 | 内容 | 规模 |
|---|---|---|
| `maimai.lxns.net/api/v0/maimai/song/list` | 舞萌全曲、标准谱+DX 谱、定数、谱师、物量 | 1360 首 / 5558 谱 |
| `maimai.lxns.net/api/v0/chunithm/song/list` | 中二全曲、五档难度 + WE | 1466 首 / 5855 谱 |
| `www.diving-fish.com/api/maimaidxprober/music_data` | 国服曲库（水鱼） | 1421 首 |
| 萌娘百科 / chunithm.org / THBWiki | rating 公式、达成率算法、版本史 | 手工核对 |

抓取结果缓存在 `_backup/arcade_raw/`，导入脚本 `importer.py` 可离线重跑。

## 3. 表结构

```sql
versions(game, code, name, name_cn, year, release_date)
songs(id, game, src_id, title, title_norm, artist, category, bpm,
      version_code, version_name, version_cn, release_date, has_cn, is_new, aliases)
charts(id, song_id, game, chart_type, difficulty, difficulty_name, color,
       level, const, note_designer, notes_total, notes_json, version_code, is_new)
docs(game, topic, title, body, keywords)
```

- `chart_type`：舞萌为 `standard` / `dx` / `utage`（宴谱）；中二为空。
- `difficulty`：0~4（舞萌第 4 档是 Re:MASTER，中二是 ULTIMA），中二 5 是 WORLD'S END。
- `color`：绿/黄/红/紫/白（舞萌）/黑（中二 ULTIMA），玩家说「白谱」就是 Re:MASTER。
- `has_cn`：水鱼国服曲库里有没有这首。**这是国服证据**，不是推测。

## 4. 版本号怎么映射的

LXNS 的 `version` 是**版本批次号**，不是自增序号，而且两套编码规则不同。

**舞萌**：`10000~19999` 是旧框体，`20000` 起是 DX。每 500 一段的 PLUS 版
只有 BUDDiES(24500) 和 PRiSM(25500) 真拆出来了，Splash/UNiVERSE/FESTiVAL
的 PLUS 都并进主段——所以按主段映射，不硬拆，否则会把 FESTiVAL PLUS 的曲
错标成 FESTiVAL。

**中二**：`10000~15500` 是国服引进前的老版本，`20000` 起是华立年份批次
（2022/2024/2025/2026/2027），每 500 是同年内第二次大更新。判断依据是
数据里出现 2022-09-08、2026-09-10 这些国服上线日，以及 `20000` 段正好
对应「中二节奏 NEW!!」。

所有映射写在 `importer.py` 的 `MAIMAI_BATCH` / `CHUNITHM_BATCH`，改完重跑即可。

## 5. 工具

| 工具 | 用途 |
|---|---|
| `arcade_song(query, game)` | 查曲目：五档定数、谱师、版本、分类、国服有无 |
| `arcade_filter(game, difficulty, min_const, max_const, version, category)` | 按条件筛曲 |
| `arcade_rating(game, entries)` | 单谱/多谱 rating 试算 |
| `arcade_version(game, version, compare)` | 版本列表 / 某版本曲目 / 两版本差异 |
| `arcade_lore(query, game)` | 玩法、公式、解禁、角色、版本史、黑话 |

## 6. 被动注入

`on_llm_request` 里做，条件是**消息含触发词**（舞萌/中二/定数/rating/白谱/
解锁/版本/国服…）**且曲名真的出现在句子里**。

注意这里是**反向匹配**：不是拿整句去搜，而是判断「曲名是不是这句话的子串」。
中文没空格，「潘多拉多少定数」整句当查询词是搜不到的——这是第一版踩的坑。

规则：
- 曲名 ≥4 字：直接找子串
- 曲名 ≥6 字：允许只命中前 6 字（`QZKago` 命中 `QZKago Requiem`）
- 曲名 3 字：只在 ≤15 字的短句里认（避免「月光」这类常见词误触）
- 手工别名 ≥2 字：直接匹配（潘多拉、白潘、系）

注入块上限 220 字，写在 `system_prompt` 末尾，不落历史。

## 7. 指令

| 指令 | 说明 |
|---|---|
| `/查歌 <曲名>` | 别名 `/定数` `/搜歌` `/mm` `/ch` |
| `/rating <定数> <达成率>` | 舞萌单谱试算 |
| `/rating ch <定数> <分数>` | 中二单谱试算 |
| `/音游帮助` | 用法 |

## 8. 公式（和代码一致，改公式必须同步改这里和 seed_docs.py）

**舞萌单谱 rating**
```
floor(定数 × min(达成率, 100.5) / 100 × 评级系数)
```
系数：SSS+ 22.4 / SSS 21.6 / SS+ 21.1 / SS 20.8 / S+ 20.3 / S 20.0 /
AAA 16.8 / AA 13.6 / A 12.8 … 总 rating = Best35 + Best15。

**中二单谱 rating**
```
定数 + 补正
```
补正锚点：SSS+(1,009,000) +2.15 / SSS(1,007,500) +2.0 / SS+(1,005,000) +1.5 /
SS(1,000,000) +1.0 / S(975,000) 0 / AA(925,000) -3.0 / A(900,000) -5.0。
区间线性插值。总 rating（VERSE 起）= (Best30 + New20) ÷ 50。

> 曾误用 Rotaeno 的分段（1010000 → +3.6），单测发现后改成 CHUNITHM 官方档位。

## 9. 已知限制

1. **定数会变**：每次版本重评，数据是 2026-11 的快照。回答「最近改过吗」要说不知道。
2. **国服版本年份是估算**：按「滞后一年」推的，`has_cn` 才是硬证据。
3. **别名不全**：只收了几十个高置信度的俗称，冷门曲的中文译名可能搜不到，
   这时用原名或关键词搜。
4. **角色资料简略**：只写了主要角色和区域机制，没有逐版本的区域曲对应表。
5. **国际服没有逐曲标注**：文档里说明「晚约半年」，不逐曲断言。
6. **WE 谱面**没有常规定数（level 恒为 0），不要拿它比难度。

## 10. 更新曲库

```bat
cd D:\QQNTBOT\apps\AstrBot\data\plugins\astrbot_plugin_arcade
:: 重新抓（可选，网络不好就用旧缓存）
curl -s "https://maimai.lxns.net/api/v0/maimai/song/list?notes=true" -o ..\..\..\..\..\_backup\arcade_raw\mm.json
D:\QQNTBOT\apps\AstrBot\.venv\Scripts\python.exe importer.py --raw D:\QQNTBOT\_backup\arcade_raw
D:\QQNTBOT\apps\AstrBot\.venv\Scripts\python.exe seed_docs.py
```

`importer.py` 会删库重建，`seed_docs.py` 必须最后跑（它会清 `docs` 表）。
导入后重启 AstrBot，日志出现 `[arcade] 曲库已加载` 才算生效。

## 11. 验证

- `_backup/test_arcade.py`：31 项，覆盖搜索/别名/筛选/两套 rating 公式/文档检索/归一化。
- 真实数据抽查：PANDORA PARADOXXX 标准谱 7+/11/13+/14+/15 → 定数 7.7/11.5/13.9/14.9/15.0，
  与萌娘词条一致；系ぎて 14.7/15.0、Xaleid◆scopiX 14.9/15.0、QZKago 14.8/14.9 均已核对。
- `scripts/verify.ps1` 第 10 项检查曲库文件与工具注册。
