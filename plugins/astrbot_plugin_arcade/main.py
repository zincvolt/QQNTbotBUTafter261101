"""舞萌DX / 中二节奏 知识库。

两条通道：

1. **工具**（`arcade_song` / `arcade_filter` / `arcade_rating` / `arcade_lore`）
   ——模型自己决定查什么。曲目定数走结构化查询，不用向量检索，
   专有名词不会召回到隔壁歌上去。
2. **被动注入**（`on_llm_request`）——群聊里提到曲子/黑话时，直接把
   那首歌的定数塞进 system_prompt。小模型很少主动调工具，这条才是
   日常真正生效的路径。

数据来自 LXNS（maimai / chunithm 曲库）与水鱼（国服曲库），
导入脚本见 importer.py，知识文档见 seed_docs.py。
"""

from __future__ import annotations

import json
import os
import re
from sys import maxsize

from astrbot.api import logger, star
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.provider import ProviderRequest

from .arcade_db import ArcadeDB

DECLARED_COMMANDS: dict[str, tuple[str, str]] = {
    "/查歌 <曲名>": ("查舞萌/中二曲目的定数与版本（别名：定数/搜歌/mm/ch）", "公开"),
    "/rating <定数> <达成率或分数>": ("单谱 rating 试算，例：/rating 14.9 100.5", "公开"),
    "/音游帮助": ("本插件的用法", "公开"),
}
DECLARED_BEHAVIOR = (
    "无唤醒词：群聊提到舞萌/中二曲名或黑话时，自动把该曲定数注入上下文；"
    "LLM 可调用 arcade_* 工具查曲库/算 rating/查玩法"
)

GAME_ALIAS = {
    "舞萌": "maimai", "maimai": "maimai", "mm": "maimai", "洗衣机": "maimai",
    "中二": "chunithm", "chunithm": "chunithm", "ch": "chunithm", "中二节奏": "chunithm",
}

# 触发被动注入的词：命中才去曲库里找，避免每句话都扫 2800 首
TRIGGER = re.compile(
    r"舞萌|maimai|中二|chunithm|街机|机台|音游|定数|rating|底分|B50|谱面|"
    r"紫谱|白谱|红谱|魔王|推分|打歌|上机|段位|皆传|彩框|金框|鸟了|AP了|"
    r"解锁|解禁|隐藏|版本|国服|日服|国际服|mm|ch\b",
    re.I,
)


class Main(star.Star):
    def __init__(self, context: star.Context) -> None:
        self.context = context
        self.db_path = os.path.join(os.path.dirname(__file__), "data", "arcade.db")
        self.db: ArcadeDB | None = None
        try:
            if os.path.exists(self.db_path):
                self.db = ArcadeDB(self.db_path)
                logger.info(f"[arcade] 曲库已加载：{self.db_path}")
            else:
                logger.warning(f"[arcade] 曲库不存在，工具禁用：{self.db_path}")
        except Exception as exc:  # noqa: BLE001 - 坏库不该拖垮 AstrBot
            logger.error(f"[arcade] 曲库加载失败：{exc}")

    # ------------------------------------------------------------ 内部
    def _fmt_song(self, song: dict, charts: list[dict]) -> str:
        head = f"《{song['title']}》"
        if song["game"] == "maimai":
            head += f" [舞萌] {song['version_name']}"
        else:
            head += f" [中二] {song['version_name']}"
        if song.get("category"):
            head += f" / {song['category']}"
        if song.get("bpm"):
            head += f" / BPM {song['bpm']}"
        # 国服状态只有舞萌有硬证据（水鱼曲库比对）；中二没有国服曲库数据源，
        # 标了反而会让模型把「数据缺失」说成「国服没有」
        if song["game"] == "maimai":
            head += " / 国服曲库有" if song.get("has_cn") else " / 国服曲库未见"
        lines = [head]
        for c in charts:
            if c["chart_type"] == "utage":
                lines.append("  宴谱（不计 rating）")
                continue
            pre = "DX " if c["chart_type"] == "dx" else ""
            const = c["const"]
            const_s = f"{const:g}" if const else "-"
            lines.append(
                f"  {pre}{c['difficulty_name']} Lv{c['level']} 定数{const_s}"
                + (f" 谱师{c['note_designer']}" if c["note_designer"] not in ("", "-") else "")
            )
        return "\n".join(lines)

    def _pick(self, query: str, game: str, limit: int = 4) -> str:
        if not self.db:
            return "曲库未加载。"
        songs = self.db.search_songs(query, game, limit)
        if not songs:
            return f"没找到和「{query}」匹配的曲子。"
        charts = self.db.charts_of([s["id"] for s in songs])
        return "\n".join(self._fmt_song(s, charts.get(s["id"], [])) for s in songs)

    # ------------------------------------------------------------ 工具
    @filter.llm_tool(name="arcade_song")
    async def arcade_song(self, event: AstrMessageEvent, query: str, game: str = "") -> str:
        """查舞萌DX/中二节奏的曲目资料：各难度定数、谱师、所属版本、分类。
        问到具体曲子（多少定数、难不难、哪个版本加的、有没有白谱）时调用。
        支持中文俗称（如「潘多拉」「白潘」「系」）。

        Args:
            query(string): 曲名或俗称
            game(string): maimai 或 chunithm；留空两个游戏都查
        """
        g = GAME_ALIAS.get((game or "").strip().lower(), game or "")
        if g not in ("", "maimai", "chunithm"):
            g = ""
        return self._pick(query, g)

    @filter.llm_tool(name="arcade_filter")
    async def arcade_filter(
        self,
        event: AstrMessageEvent,
        game: str,
        difficulty: str = "",
        min_const: float = 0,
        max_const: float = 0,
        version: str = "",
        category: str = "",
        limit: int = 12,
    ) -> str:
        """按条件筛选曲目。例如「舞萌 14.5 以上的紫谱」「中二 BUDDiES 的新曲」
        「定数 13 到 13.5 的红谱」。

        Args:
            game(string): maimai 或 chunithm
            difficulty(string): BASIC/ADVANCED/EXPERT/MASTER/Re:MASTER/ULTIMA，留空不限
            min_const(float): 定数下限
            max_const(float): 定数上限，0 表示不限
            version(string): 版本关键字，如 BUDDiES、PRiSM、X-VERSE
            category(string): 分类关键字，如 东方、VOCALOID、原创
            limit(int): 最多几条，默认 12
        """
        if not self.db:
            return "曲库未加载。"
        g = GAME_ALIAS.get((game or "").strip().lower(), game or "")
        if g not in ("maimai", "chunithm"):
            return "game 只能是 maimai 或 chunithm。"
        rows = self.db.filter_songs(
            g, difficulty, min_const, max_const, version, category, min(max(int(limit or 12), 1), 30)
        )
        if not rows:
            return "没有符合条件的曲子。"
        out = [f"{'舞萌' if g == 'maimai' else '中二'} 共 {len(rows)} 条（按定数降序）："]
        for r in rows:
            pre = "DX " if r["chart_type"] == "dx" else ""
            out.append(
                f"  《{r['title']}》 {pre}{r['difficulty_name']} Lv{r['level']} 定数{r['const']:g}"
                f" / {r['version_name']}"
            )
        return "\n".join(out)

    @filter.llm_tool(name="arcade_rating")
    async def arcade_rating(self, event: AstrMessageEvent, game: str, entries: str) -> str:
        """算单谱或一组成绩的 rating。舞萌用达成率，中二用分数。
        entries 是 JSON 数组字符串：
        舞萌 [{"const":14.9,"rate":100.5}]；中二 [{"const":14.5,"score":1007500}]

        Args:
            game(string): maimai 或 chunithm
            entries(string): 成绩 JSON 数组
        """
        if not self.db:
            return "曲库未加载。"
        g = GAME_ALIAS.get((game or "").strip().lower(), game or "")
        try:
            data = json.loads(entries)
            assert isinstance(data, list) and data
        except Exception:
            return 'entries 必须是数组，例如 [{"const":14.9,"rate":100.5}]'
        out = []
        vals = []
        for e in data[:60]:
            try:
                const = float(e["const"])
                if g == "chunithm":
                    score = int(float(e["score"]))
                    r = self.db.calc_chunithm(const, score)
                    out.append(f"  定数{const:g} 分数{score} → {r['value']:.3f}（补正 {r['bonus']:+.2f}）")
                    vals.append(r["value"])
                else:
                    rate = float(e["rate"])
                    r = self.db.calc_maimai(const, rate)
                    tag = f" {r['rank']}" if r["rank"] else ""
                    out.append(f"  定数{const:g} 达成率{rate:g}%{tag} → {r['value']}")
                    vals.append(r["value"])
            except Exception:
                out.append(f"  跳过无效条目：{e}")
        if not vals:
            return "没有有效成绩。"
        if g == "chunithm":
            total = f"平均 {sum(vals)/len(vals):.3f}"
        else:
            total = f"合计 {sum(vals)}（Best 取前 N 张相加）"
        return "\n".join([f"{'舞萌' if g == 'maimai' else '中二'} 单谱 rating："] + out + [total])

    @filter.llm_tool(name="arcade_version")
    async def arcade_version(
        self, event: AstrMessageEvent, game: str, version: str = "", compare: str = ""
    ) -> str:
        """查版本：不传 version 时列出该游戏所有版本及曲数；
        传 version 给出该版本曲目；同时传 compare 则对比两个版本的差异。
        问「2026 和 2027 有什么区别」「这个版本加了什么」时调用。

        Args:
            game(string): maimai 或 chunithm
            version(string): 版本名或年份，如 BUDDiES、PRiSM、X-VERSE、2027
            compare(string): 要对比的另一个版本，留空则不对比
        """
        if not self.db:
            return "曲库未加载。"
        g = GAME_ALIAS.get((game or "").strip().lower(), game or "")
        if g not in ("maimai", "chunithm"):
            return "game 只能是 maimai 或 chunithm。"
        rows = self.db.versions(g)
        if not version:
            out = [f"{'舞萌' if g == 'maimai' else '中二'} 共 {len(rows)} 个版本："]
            for r in rows:
                out.append(f"  [{r['code']}] {r['name']}（{r['name_cn'] or '-'}，{r['year']}）{r['songs']} 首")
            return "\n".join(out)

        va = self.db.resolve_version(g, version)
        if not va:
            return f"没找到版本「{version}」。"
        songs = self.db.version_songs(g, va["code"], 25)
        head = f"{va['name']}（{va['name_cn'] or '-'}，{va['year']}）共 {va['songs']} 首"
        if compare:
            vb = self.db.resolve_version(g, compare)
            if not vb:
                return head + f"\n但没找到对比版本「{compare}」。"
            diff = self.db.version_diff(g, va["code"], vb["code"])
            out = [f"{va['name']} vs {vb['name']}："]
            out.append(f"  {va['name']} 独有 {len(diff['only_a'])} 首")
            if diff["only_a"]:
                out.append("    " + "、".join(diff["only_a"][:15]))
            out.append(f"  {vb['name']} 独有 {len(diff['only_b'])} 首")
            if diff["only_b"]:
                out.append("    " + "、".join(diff["only_b"][:15]))
            out.append(f"  两版共有 {diff['both']} 首")
            return "\n".join(out)

        out = [head + "，前 25 首："]
        out += [f"  {s['title']}（{s['category']}）" for s in songs]
        if va["songs"] > 25:
            out.append(f"  ……还有 {va['songs'] - 25} 首")
        return "\n".join(out)

    @filter.llm_tool(name="arcade_lore")
    async def arcade_lore(self, event: AstrMessageEvent, query: str, game: str = "") -> str:
        """查玩法规则、rating 算法、解禁机制、角色/区域、版本历史、黑话术语。
        问「怎么算 rating」「白谱怎么解锁」「ULTIMA 是什么」「国服和日服区别」时调用。

        Args:
            query(string): 问题关键词，如 rating、解锁、白谱、术语、版本
            game(string): maimai 或 chunithm，留空不限
        """
        if not self.db:
            return "曲库未加载。"
        g = GAME_ALIAS.get((game or "").strip().lower(), game or "")
        if g not in ("", "maimai", "chunithm"):
            g = ""
        docs = self.db.search_docs(query, g, 2)
        if not docs:
            return "知识库里没有相关条目。"
        return "\n\n".join(f"【{d['title']}】\n{d['body']}" for d in docs)

    # ------------------------------------------------------------ 被动注入
    @filter.on_llm_request()
    async def inject_song_context(self, event: AstrMessageEvent, req: ProviderRequest) -> None:
        """群聊里提到曲名/黑话时，把该曲定数塞进 system_prompt。

        小模型不会自己调工具，这条是日常真正生效的路径。只在命中触发词
        且确实搜到高置信度曲目时才注入，避免每句话都加噪音。
        """
        if not self.db:
            return
        text = (event.message_str or "").strip()
        if len(text) < 3 or len(text) > 300:
            return
        if not TRIGGER.search(text):
            return

        best = self.db.extract_songs(text, 2)
        if not best:
            return
        charts = self.db.charts_of([s["id"] for s in best])
        block = "\n".join(self._fmt_song(s, charts.get(s["id"], [])) for s in best)

        # 控制在 220 字以内，别把群聊上下文挤掉
        if len(block) > 220:
            block = block[:220] + "…"
        logger.info(f"[arcade] inject {len(best)} song(s) | {text[:24]}")
        req.system_prompt = (req.system_prompt or "") + (
            "\n\n[曲库资料，来自本地舞萌/中二数据库，可直接引用；"
            "没列出的曲子说明库里没有，不要编定数]\n" + block
        )

    # ------------------------------------------------------------ 指令
    @filter.command("查歌", alias={"定数", "搜歌", "mm", "ch"}, priority=maxsize)
    async def cmd_song(self, event: AstrMessageEvent) -> None:
        """查曲目定数：/查歌 潘多拉"""
        arg = (event.message_str or "").split(maxsplit=1)
        query = arg[1].strip() if len(arg) > 1 else ""
        if not query:
            event.stop_event()
            await event.send(event.plain_result(
                "用法：/查歌 <曲名或俗称>\n例：/查歌 潘多拉、/查歌 系ぎて、/查歌 QZKago"
            ))
            return
        event.stop_event()
        await event.send(event.plain_result(self._pick(query, "", 3)))

    @filter.command("rating", alias={"算分"}, priority=maxsize)
    async def cmd_rating(self, event: AstrMessageEvent) -> None:
        """试算单谱 rating：/rating 14.9 100.5 或 /rating ch 14.5 1007500"""
        parts = (event.message_str or "").split()
        # parts[0] 是指令名
        args = parts[1:]
        game = "maimai"
        if args and args[0].lower() in ("ch", "chunithm", "中二"):
            game = "chunithm"
            args = args[1:]
        if len(args) < 2:
            event.stop_event()
            await event.send(event.plain_result(
                "用法：/rating <定数> <达成率>\n"
                "  舞萌：/rating 14.9 100.5\n"
                "  中二：/rating ch 14.5 1007500"
            ))
            return
        try:
            const = float(args[0])
            val = float(args[1])
        except ValueError:
            event.stop_event()
            await event.send(event.plain_result("定数和成绩都要是数字。"))
            return
        event.stop_event()
        if game == "chunithm":
            r = self.db.calc_chunithm(const, int(val)) if self.db else None
            if not r:
                await event.send(event.plain_result("曲库未加载。"))
                return
            await event.send(event.plain_result(
                f"定数 {const:g} / 分数 {int(val)}\n"
                f"单谱 rating = {r['value']:.3f}（补正 {r['bonus']:+.2f}）"
            ))
        else:
            r = self.db.calc_maimai(const, val) if self.db else None
            if not r:
                await event.send(event.plain_result("曲库未加载。"))
                return
            await event.send(event.plain_result(
                f"定数 {const:g} / 达成率 {val:g}%{(' ' + r['rank']) if r['rank'] else ''}\n"
                f"单谱 rating = {r['value']}（系数 {r['coef']}）"
            ))

    @filter.command("音游帮助", priority=maxsize)
    async def cmd_help(self, event: AstrMessageEvent) -> None:
        """本插件用法"""
        event.stop_event()
        await event.send(event.plain_result(
            "舞萌DX / 中二节奏 知识库\n"
            "/查歌 <曲名>   查定数、版本、谱师（支持「潘多拉」「白潘」这类俗称）\n"
            "/rating 14.9 100.5   舞萌单谱试算\n"
            "/rating ch 14.5 1007500   中二单谱试算\n"
            "也可以直接问：某首歌多少定数、rating 怎么算、白谱怎么解锁、国服和日服区别。"
        ))
