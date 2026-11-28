"""arcade.db 的查询层。

设计取舍：曲名不走向量检索。2800 首专有名词（日文假名、英文大小写、
罗马字）用 embedding 经常召回错，而且每次都要过一遍 8097。这里用
「归一化 + 别名 + 前缀/包含 + 编辑距离」四级打分，结果确定、可控、快。

所有公开方法都返回纯文本，方便直接塞给模型。
"""

from __future__ import annotations

import difflib
import json
import re
import sqlite3
import unicodedata

MAIMAI_DIFFS = ["BASIC", "ADVANCED", "EXPERT", "MASTER", "Re:MASTER"]
CHUNITHM_DIFFS = ["BASIC", "ADVANCED", "EXPERT", "MASTER", "ULTIMA", "WORLD'S END"]

# 手工别名（中文黑话 / 简称）。只收确定在玩家圈里通用的，
# 宁缺勿错——错的别名比没有更糟。
ALIASES = {
    "PANDORA PARADOXXX": "潘多拉|白潘|帕拉多克斯|潘多拉悖论",
    "系ぎて": "系|白系|tsunagite",
    "the EmpErroR": "皇帝|emperor",
    "QZKago Requiem": "qz|qzkago|奎兹卡戈",
    "Oshama Scramble!": "oshama|欧沙玛",
    "Glorious Crown": "gc|glorious|荣耀之冠",
    "Grievous Lady": "gl|悲伤女士",
    "Fracture Ray": "fr|碎裂射线",
    "B.B.K.K.B.K.K.": "bbkk|bbk",
    "World Vanquisher": "wv|世界征服者",
    "Xaleid◆scopiX": "xaleid|xaleidoscope|万花筒",
    "Halcyon": "halcyon|翠鸟",
    "conflict": "conflict|冲突",
    "TEmPTaTiON": "temptation|诱惑",
    "Destr0yer": "destroyer|毁灭者",
    "VERTeX": "vertex|顶点",
    "Alea jacta est!": "alea",
    "Metamorphose": "metamorphose| metamorphosis",
    "Rrhar'il": "rrh|瑞哈里尔",
    "Latent Kingdom": "lk|潜在王国",
    "raputa": "raputa|拉普塔",
    "Åntinomiε": "antinomie|安提诺米",
    "Cryptarithm": "cryptarithm|密码算术",
    "HYP3RTRIBE": "hypertribe",
    "美夜月鏡": "biyeyuejing|美夜月镜",
    "躯樹の墓守": "躯树|qukuri|墓守",
}


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "").lower()
    return re.sub(r"[\s\-_·・'\"“”‘’!！?？,，.。:：;；()（）\[\]【】~～/\\◆]+", "", s)


def _tokens(s: str) -> list[str]:
    return [t for t in re.split(r"[\s\-_·・/]+", (s or "").strip()) if t]


class ArcadeDB:
    """曲库 / 谱面 / 知识文档的统一查询入口。"""

    def __init__(self, path: str) -> None:
        self.path = path
        self._songs: list[dict] = []
        self._load()

    # ------------------------------------------------------------ 载入
    def _load(self) -> None:
        con = sqlite3.connect(self.path)
        con.row_factory = sqlite3.Row
        rows = con.execute(
            "SELECT id, game, title, title_norm, artist, category, bpm, "
            "version_name, version_cn, has_cn, aliases FROM songs"
        ).fetchall()
        self._songs = [dict(r) for r in rows]
        for s in self._songs:
            extra = ALIASES.get(s["title"], "")
            if extra:
                s["aliases"] = (s["aliases"] + "|" + extra) if s["aliases"] else extra
            s["_alias_norm"] = "|".join(norm(a) for a in (s["aliases"] or "").split("|") if a)
            s["_alias_list"] = [norm(a) for a in (s["aliases"] or "").split("|") if a]
        con.close()

    # ------------------------------------------------------------ 反向匹配
    def extract_songs(self, text: str, limit: int = 2) -> list[dict]:
        """在整段消息里找曲名，而不是拿消息当查询词。

        中文没有空格，「潘多拉多少定数」整句去搜是搜不到的，
        必须反过来判断「曲名是不是这句话的子串」。三条规则：
        曲名 >=4 字直接找子串；>=6 字允许只命中前缀（QZKago）；
        3 字曲名只在短句里认，避免「月光」这类常见词误触。
        """
        t = norm(text)
        if not t:
            return []
        hits: list[tuple[int, dict]] = []
        for s in self._songs:
            tn = s["title_norm"]
            sc = 0
            if len(tn) >= 4 and tn in t:
                sc = 900 + min(len(tn), 60)
            elif len(tn) >= 6 and tn[:6] in t:
                sc = 820
            elif len(tn) == 3 and len(t) <= 15 and tn in t:
                sc = 800
            if not sc:
                for a in s["_alias_list"]:
                    if len(a) >= 2 and a in t:
                        sc = 850 + min(len(a), 40)
                        break
            if sc:
                hits.append((sc, s))
        hits.sort(key=lambda x: (-x[0], len(x[1]["title"])))
        return [s for _, s in hits[:limit]]

    # ------------------------------------------------------------ 搜索
    def _score(self, q: str, song: dict) -> int:
        t = song["title_norm"]
        if not q:
            return 0
        if q == t:
            return 1000
        if t.startswith(q):
            return 900 - min(len(t) - len(q), 100)
        if q in t:
            return 800 - min(len(t) - len(q), 100)
        if q in song["_alias_norm"]:
            return 850 - min(len(t), 100)
        toks = [norm(x) for x in _tokens(q)]
        if len(toks) > 1 and all(x in t for x in toks):
            return 650
        ratio = difflib.SequenceMatcher(None, q, t).ratio()
        if ratio >= 0.55:
            return int(ratio * 550)
        return 0

    def search_songs(
        self, query: str, game: str = "", limit: int = 6
    ) -> list[dict]:
        q = norm(query)
        scored = []
        for s in self._songs:
            if game and s["game"] != game:
                continue
            sc = self._score(q, s)
            if sc:
                scored.append((sc, s))
        scored.sort(key=lambda x: (-x[0], len(x[1]["title"])))
        return [s for _, s in scored[:limit]]

    # ------------------------------------------------------------ 谱面
    def charts_of(self, song_ids: list[int]) -> dict[int, list[dict]]:
        if not song_ids:
            return {}
        marks = ",".join("?" * len(song_ids))
        con = sqlite3.connect(self.path)
        con.row_factory = sqlite3.Row
        rows = con.execute(
            f"SELECT song_id, chart_type, difficulty, difficulty_name, color, "
            f"level, const, note_designer, notes_total, notes_json FROM charts "
            f"WHERE song_id IN ({marks}) ORDER BY song_id, chart_type, difficulty",
            song_ids,
        ).fetchall()
        con.close()
        out: dict[int, list[dict]] = {}
        for r in rows:
            out.setdefault(r["song_id"], []).append(dict(r))
        return out

    def filter_songs(
        self,
        game: str = "",
        difficulty: str = "",
        min_const: float = 0,
        max_const: float = 0,
        version: str = "",
        category: str = "",
        limit: int = 15,
    ) -> list[dict]:
        where = ["c.const > 0"]
        args: list = []
        if game:
            where.append("s.game = ?")
            args.append(game)
        if difficulty:
            where.append("c.difficulty_name = ?")
            args.append(difficulty.upper())
        if min_const:
            where.append("c.const >= ?")
            args.append(min_const)
        if max_const:
            where.append("c.const <= ?")
            args.append(max_const)
        if version:
            where.append("(s.version_name LIKE ? OR s.version_cn LIKE ?)")
            args += [f"%{version}%", f"%{version}%"]
        if category:
            where.append("s.category LIKE ?")
            args.append(f"%{category}%")
        where.append("c.chart_type != 'utage'")
        sql = (
            "SELECT s.id, s.game, s.title, s.version_name, s.version_cn, s.category, "
            "c.difficulty_name, c.level, c.const, c.chart_type FROM songs s "
            "JOIN charts c ON c.song_id = s.id WHERE "
            + " AND ".join(where)
            + " ORDER BY c.const DESC, s.title LIMIT ?"
        )
        args.append(limit)
        con = sqlite3.connect(self.path)
        con.row_factory = sqlite3.Row
        rows = [dict(r) for r in con.execute(sql, args).fetchall()]
        con.close()
        return rows

    # ------------------------------------------------------------ 计算
    @staticmethod
    def maimai_rank_coef(rate: float) -> tuple[str, float]:
        """达成率 -> (评级, 系数)。系数表见 docs: maimai/rating。"""
        if rate >= 100.5:
            return "SSS+", 22.4
        if rate >= 100.0:
            return "SSS", 21.6
        if rate >= 99.5:
            return "SS+", 21.1
        if rate >= 99.0:
            return "SS", 20.8
        if rate >= 98.0:
            return "S+", 20.3
        if rate >= 97.0:
            return "S", 20.0
        if rate >= 94.0:
            return "AAA", 16.8
        if rate >= 90.0:
            return "AA", 13.6
        if rate >= 80.0:
            return "A", 12.8
        if rate >= 75.0:
            return "BBB", 12.0
        if rate >= 70.0:
            return "BB", 11.2
        if rate >= 60.0:
            return "B", 9.6
        if rate >= 50.0:
            return "C", 8.0
        if rate >= 40.0:
            return "D", 6.4
        if rate >= 30.0:
            return "", 4.8
        if rate >= 20.0:
            return "", 3.2
        if rate >= 10.0:
            return "", 1.6
        return "", 0.0

    def calc_maimai(self, const: float, rate: float) -> dict:
        rank, coef = self.maimai_rank_coef(rate)
        capped = min(rate, 100.5)
        value = int(const * capped / 100 * coef)
        return {"rank": rank, "coef": coef, "value": value}

    @staticmethod
    def chunithm_bonus(score: int) -> float:
        """分数 -> 单谱定数补正（CHUNITHM 现行档位，区间内线性插值）。

        锚点：SSS+ 1,009,000=+2.15 / SSS 1,007,500=+2.0 / SS+ 1,005,000=+1.5
        / SS 1,000,000=+1.0 / S 975,000=0 / AA 925,000=-3.0 / A 900,000=-5.0。
        900,000 以下是近似值（官方只给了 BBB 的换算公式，实战意义不大）。
        """
        s = score
        if s >= 1009000:
            return 2.15
        if s >= 1007500:
            return 2.0 + (s - 1007500) / 100 * 0.01
        if s >= 1005000:
            return 1.5 + (s - 1005000) / 500 * 0.1
        if s >= 1000000:
            return 1.0 + (s - 1000000) / 1000 * 0.1
        if s >= 990000:
            return 0.6 + (s - 990000) / 2500 * 0.1
        if s >= 975000:
            return 0.0 + (s - 975000) / 2500 * 0.1
        if s >= 925000:
            return -3.0 + (s - 925000) / 50000 * 3.0
        if s >= 900000:
            return -5.0 + (s - 900000) / 25000 * 2.0
        if s >= 800000:
            return -7.0 + (s - 800000) / 100000 * 2.0
        if s >= 500000:
            return -8.0 + (s - 500000) / 300000 * 1.0
        return -99.0

    def calc_chunithm(self, const: float, score: int) -> dict:
        bonus = self.chunithm_bonus(score)
        return {"bonus": round(bonus, 3), "value": round(const + bonus, 3)}

    # ------------------------------------------------------------ 版本
    def versions(self, game: str) -> list[dict]:
        con = sqlite3.connect(self.path)
        con.row_factory = sqlite3.Row
        rows = [dict(r) for r in con.execute(
            "SELECT v.code, v.name, v.name_cn, v.year, COUNT(s.id) AS songs "
            "FROM versions v LEFT JOIN songs s ON s.game=v.game AND s.version_code=v.code "
            "WHERE v.game=? GROUP BY v.code ORDER BY v.code",
            (game,),
        ).fetchall()]
        con.close()
        return rows

    def resolve_version(self, game: str, keyword: str) -> dict | None:
        """把「X-VERSE」「2027」「BUDDiES」这类输入解析成一个版本。

        优先精确相等，其次取最短的包含匹配——否则「X-VERSE」会先撞上
        「X-VERSE-X」，把答案带偏一整个版本。
        """
        key = norm(keyword)
        if not key:
            return None
        rows = self.versions(game)
        for r in rows:
            if norm(r["name"]) == key or norm(r["name_cn"] or "") == key:
                return r
        cands = []
        for r in rows:
            for c in (r["name"], r["name_cn"] or ""):
                nc = norm(c)
                if nc and (key in nc or nc in key):
                    cands.append((len(nc), r))
        cands.sort(key=lambda x: x[0])
        return cands[0][1] if cands else None

    def version_songs(self, game: str, code: int, limit: int = 40) -> list[dict]:
        con = sqlite3.connect(self.path)
        con.row_factory = sqlite3.Row
        rows = [dict(r) for r in con.execute(
            "SELECT title, category, version_name FROM songs "
            "WHERE game=? AND version_code=? ORDER BY title LIMIT ?",
            (game, code, limit),
        ).fetchall()]
        con.close()
        return rows

    def version_diff(self, game: str, code_a: int, code_b: int) -> dict:
        """对比两个版本的曲目集合。返回只在 A / 只在 B / 共有。"""
        con = sqlite3.connect(self.path)
        a = {r[0] for r in con.execute(
            "SELECT title_norm FROM songs WHERE game=? AND version_code=?", (game, code_a))}
        b = {r[0] for r in con.execute(
            "SELECT title_norm FROM songs WHERE game=? AND version_code=?", (game, code_b))}
        names = {}
        for r in con.execute(
            "SELECT title_norm, title FROM songs WHERE game=? AND version_code IN (?,?)",
            (game, code_a, code_b),
        ):
            names.setdefault(r[0], r[1])
        con.close()
        return {
            "only_a": [names[k] for k in sorted(a - b)],
            "only_b": [names[k] for k in sorted(b - a)],
            "both": len(a & b),
        }

    # ------------------------------------------------------------ 文档
    def search_docs(self, query: str, game: str = "", limit: int = 2) -> list[dict]:
        q = norm(query)
        toks = [norm(t) for t in _tokens(query)]
        con = sqlite3.connect(self.path)
        con.row_factory = sqlite3.Row
        rows = [dict(r) for r in con.execute(
            "SELECT game, topic, title, body, keywords FROM docs"
        ).fetchall()]
        con.close()

        scored = []
        for d in rows:
            if game and d["game"] not in (game, "both"):
                continue
            hay = norm(d["title"] + d["keywords"] + d["body"])
            sc = 0
            if q and q in norm(d["title"]):
                sc += 50
            if q and q in norm(d["keywords"]):
                sc += 40
            if q and q in hay:
                sc += 20
            sc += sum(10 for t in toks if t and t in norm(d["keywords"]))
            if sc:
                scored.append((sc, d))
        scored.sort(key=lambda x: -x[0])
        return [d for _, d in scored[:limit]]
