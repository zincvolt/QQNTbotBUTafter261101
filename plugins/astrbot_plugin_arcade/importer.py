"""舞萌 / 中二 曲库导入。

数据源（均为公开 API，抓取结果缓存在 _backup/arcade_raw/）：
  - LXNS maimai  song/list   1360 首，含标准谱与 DX 谱的定数、谱师、物量
  - LXNS chunithm song/list  1466 首，含 BASIC..ULTIMA 五档
  - 水鱼 maimaidxprober     1421 首国服曲库，用于判定「国服有没有这首」

用法：
    python importer.py --raw D:/QQNTBOT/_backup/arcade_raw --out data/arcade.db
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import unicodedata

# ---------------------------------------------------------------- 版本映射

# maimai：LXNS 的 version 是「版本批次号」，不是自增序号。
# 10000~19999 是旧框体，20000 起是 DX；每 500 一段的 PLUS 版单独编段，
# 但只有 BUDDiES(24500) 和 PRiSM(25500) 真的拆出来了，Splash/UNiVERSE/
# FESTiVAL 的 PLUS 都并进了主段——所以按主段映射，不硬拆 PLUS，
# 否则会把「FESTiVAL PLUS 的曲」错标成 FESTiVAL。
MAIMAI_BATCH = [
    (10000, "maimai", 2012),
    (11000, "maimai PLUS", 2012),
    (12000, "maimai GreeN", 2013),
    (13000, "maimai GreeN PLUS", 2014),
    (14000, "maimai ORANGE", 2014),
    (15000, "maimai ORANGE PLUS", 2015),
    (16000, "maimai PiNK", 2015),
    (17000, "maimai PiNK PLUS", 2016),
    (18000, "maimai MURASAKi", 2016),
    (18500, "maimai MURASAKi PLUS", 2017),
    (19000, "maimai MiLK", 2017),
    (19500, "maimai MiLK PLUS", 2018),
    (19900, "maimai FiNALE", 2018),
    (20000, "maimai DX", 2019),
    (20100, "maimai DX PLUS", 2020),
    (21000, "maimai DX Splash", 2020),
    (21500, "maimai DX Splash PLUS", 2021),
    (22000, "maimai DX UNiVERSE", 2021),
    (22500, "maimai DX UNiVERSE PLUS", 2022),
    (23000, "maimai DX FESTiVAL", 2022),
    (23500, "maimai DX FESTiVAL PLUS", 2023),
    (24000, "maimai DX BUDDiES", 2023),
    (24500, "maimai DX BUDDiES PLUS", 2024),
    (25000, "maimai DX PRiSM", 2024),
    (25500, "maimai DX PRiSM PLUS", 2025),
    (26000, "maimai DX CiRCLE", 2025),
    (26500, "maimai DX CiRCLE PLUS", 2026),
    (27000, "maimai DX MAGiCAL", 2026),
]

# 国服「舞萌DX」按年份叫，与日服版本的对应（华立 2019-12 引进 DX，
# 此后每年秋季跟一个大版本，整体落后日服约 1 年）。
MAIMAI_CN_NAME = {
    "maimai DX": "舞萌DX",
    "maimai DX PLUS": "舞萌DX",
    "maimai DX Splash": "舞萌DX 2021",
    "maimai DX UNiVERSE": "舞萌DX 2022",
    "maimai DX FESTiVAL": "舞萌DX 2023",
    "maimai DX BUDDiES": "舞萌DX 2024",
    "maimai DX PRiSM": "舞萌DX 2025",
    "maimai DX CiRCLE": "舞萌DX 2026",
    "maimai DX MAGiCAL": "舞萌DX 2027",
}

# CHUNITHM：LXNS 这份数据的 version 实际上是「国服批次」——
# 10000~15500 是国服引进前的老版本（日服名），20000 起按华立年份走，
# 每 500 是同年内的第二次大更新。2022-09-08 / 2026-09-10 这些
# 明显的国服上线日也印证了这一点。
CHUNITHM_BATCH = [
    (10000, "CHUNITHM", 2015, None),
    (10500, "CHUNITHM PLUS", 2016, None),
    (11000, "CHUNITHM AIR", 2016, None),
    (11500, "CHUNITHM AIR PLUS", 2017, None),
    (12000, "CHUNITHM STAR", 2017, None),
    (12500, "CHUNITHM STAR PLUS", 2018, None),
    (13000, "CHUNITHM AMAZON", 2018, None),
    (13500, "CHUNITHM AMAZON PLUS", 2019, None),
    (14000, "CHUNITHM CRYSTAL", 2019, None),
    (14500, "CHUNITHM CRYSTAL PLUS", 2020, None),
    (15000, "CHUNITHM PARADISE", 2021, None),
    (15500, "CHUNITHM PARADISE LOST", 2021, None),
    (20000, "CHUNITHM NEW!!", 2022, "中二节奏 NEW!!"),
    (20500, "CHUNITHM NEW PLUS!!", 2022, "中二节奏 NEW!!"),
    (21000, "CHUNITHM SUN", 2023, "中二节奏 2024"),
    (21500, "CHUNITHM SUN PLUS", 2023, "中二节奏 2024"),
    (22000, "CHUNITHM LUMINOUS", 2024, "中二节奏 2025"),
    (22500, "CHUNITHM LUMINOUS PLUS", 2024, "中二节奏 2025"),
    (23000, "CHUNITHM X-VERSE", 2025, "中二节奏 2026"),
    (24000, "CHUNITHM X-VERSE-X", 2026, "中二节奏 2027"),
]

MAIMAI_DIFFS = ["BASIC", "ADVANCED", "EXPERT", "MASTER", "Re:MASTER"]
# 第 6 档是 WORLD'S END：特殊玩法谱面，没有常规定数（数据里 level 恒为 "0"）
CHUNITHM_DIFFS = ["BASIC", "ADVANCED", "EXPERT", "MASTER", "ULTIMA", "WORLD'S END"]

# 谱面颜色，玩家说「白谱」「紫谱」时的实际所指
DIFF_COLOR = {
    ("maimai", 0): "绿",
    ("maimai", 1): "黄",
    ("maimai", 2): "红",
    ("maimai", 3): "紫",
    ("maimai", 4): "白",
    ("chunithm", 0): "绿",
    ("chunithm", 1): "黄",
    ("chunithm", 2): "红",
    ("chunithm", 3): "紫",
    ("chunithm", 4): "黑",
    ("chunithm", 5): "特殊",
}


def norm_title(s: str) -> str:
    """曲名归一化：全半角、大小写、空白、标点全部抹平，只留正文。

    别名匹配、跨库比对都走这一套，避免「PANDORA PARADOXXX」与
    「pandora paradoxxx 」「ＰＡＮＤＯＲＡ」互相认不出。
    """
    s = unicodedata.normalize("NFKC", s or "").lower()
    s = re.sub(r"[\s\-_·・'\"“”‘’!！?？,，.。:：;；()（）\[\]【】~～/\\]+", "", s)
    return s


def batch_lookup(code: int, table) -> tuple:
    """找 code 所属的段（table 按起始号升序）。"""
    hit = table[0]
    for row in table:
        if code >= row[0]:
            hit = row
        else:
            break
    return hit


def build(raw: str, out: str) -> None:
    mm = json.load(open(os.path.join(raw, "mm.json"), encoding="utf-8"))["songs"]
    ch = json.load(open(os.path.join(raw, "ch.json"), encoding="utf-8"))["songs"]
    df = json.load(open(os.path.join(raw, "df.json"), encoding="utf-8"))

    # 国服曲库索引：归一化曲名 -> 水鱼条目
    cn_index = {}
    for row in df:
        cn_index.setdefault(norm_title(row["title"]), row)

    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    if os.path.exists(out):
        os.remove(out)
    con = sqlite3.connect(out)
    con.executescript(
        """
        PRAGMA journal_mode=WAL;
        CREATE TABLE versions (
            game TEXT, code INTEGER, name TEXT, name_cn TEXT, year INTEGER,
            release_date TEXT, PRIMARY KEY (game, code)
        );
        CREATE TABLE songs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            game TEXT, src_id TEXT, title TEXT, title_norm TEXT,
            artist TEXT, category TEXT, bpm INTEGER,
            version_code INTEGER, version_name TEXT, version_cn TEXT,
            release_date TEXT, has_cn INTEGER, is_new INTEGER,
            aliases TEXT DEFAULT ''
        );
        CREATE TABLE charts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            song_id INTEGER, game TEXT, chart_type TEXT,
            difficulty INTEGER, difficulty_name TEXT, color TEXT,
            level TEXT, const REAL, note_designer TEXT,
            notes_total INTEGER, notes_json TEXT,
            version_code INTEGER, is_new INTEGER
        );
        CREATE INDEX idx_song_norm ON songs(title_norm);
        CREATE INDEX idx_song_ver  ON songs(game, version_code);
        CREATE INDEX idx_chart_song ON charts(song_id);
        CREATE INDEX idx_chart_const ON charts(game, const);
        CREATE TABLE docs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            game TEXT, topic TEXT, title TEXT, body TEXT, keywords TEXT
        );
        """
    )

    # ---- maimai
    mm_versions = {}
    for s in mm:
        code = s["version"]
        start, name, year = batch_lookup(code, MAIMAI_BATCH)[:3]
        mm_versions.setdefault(code, (name, year))
        con.execute(
            "INSERT OR IGNORE INTO versions VALUES (?,?,?,?,?,?)",
            ("maimai", code, name, MAIMAI_CN_NAME.get(name, name), year, s.get("release_date") or ""),
        )

    n_song = n_chart = 0
    for s in mm:
        code = s["version"]
        name, year = mm_versions[code]
        key = norm_title(s["title"])
        cn = cn_index.get(key)
        cur = con.execute(
            "INSERT INTO songs (game,src_id,title,title_norm,artist,category,bpm,"
            "version_code,version_name,version_cn,release_date,has_cn,is_new) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,0)",
            (
                "maimai", str(s["id"]), s["title"], key, s.get("artist") or "",
                s.get("genre") or "", s.get("bpm") or 0, code, name,
                # 国服年份名是「按滞后一年推算」的，只作参考；
                # 真正的国服证据看 has_cn（水鱼曲库里有没有）
                MAIMAI_CN_NAME.get(name, ""),
                s.get("release_date") or "", 1 if cn else 0,
            ),
        )
        sid = cur.lastrowid
        n_song += 1
        for ctype, charts in (s.get("difficulties") or {}).items():
            for c in charts:
                d = c.get("difficulty")
                con.execute(
                    "INSERT INTO charts (song_id,game,chart_type,difficulty,"
                    "difficulty_name,color,level,const,note_designer,notes_total,"
                    "notes_json,version_code,is_new) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,0)",
                    (
                        sid, "maimai", ctype, d, MAIMAI_DIFFS[d], DIFF_COLOR[("maimai", d)],
                        c.get("level") or "", c.get("level_value") or 0,
                        c.get("note_designer") or "",
                        (c.get("notes") or {}).get("total") or 0,
                        json.dumps(c.get("notes") or {}, ensure_ascii=False),
                        c.get("version") or code,
                    ),
                )
                n_chart += 1

    # ---- chunithm
    for s in ch:
        code = s["version"]
        row = batch_lookup(code, CHUNITHM_BATCH)
        name, year, cn_name = row[1], row[2], row[3]
        con.execute(
            "INSERT OR IGNORE INTO versions VALUES (?,?,?,?,?,?)",
            ("chunithm", code, name, cn_name or name, year, s.get("release_date") or ""),
        )
        cur = con.execute(
            "INSERT INTO songs (game,src_id,title,title_norm,artist,category,bpm,"
            "version_code,version_name,version_cn,release_date,has_cn,is_new) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,0)",
            (
                "chunithm", str(s["id"]), s["title"], norm_title(s["title"]),
                s.get("artist") or "", s.get("genre") or "", s.get("bpm") or 0,
                code, name, cn_name or name, s.get("release_date") or "",
                1 if cn_name else 0,
            ),
        )
        sid = cur.lastrowid
        n_song += 1
        for c in s.get("difficulties") or []:
            d = c.get("difficulty")
            con.execute(
                "INSERT INTO charts (song_id,game,chart_type,difficulty,"
                "difficulty_name,color,level,const,note_designer,notes_total,"
                "notes_json,version_code,is_new) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,0)",
                (
                    sid, "chunithm", "", d, CHUNITHM_DIFFS[d], DIFF_COLOR[("chunithm", d)],
                    c.get("level") or "", c.get("level_value") or 0,
                    c.get("note_designer") or "",
                    (c.get("notes") or {}).get("total") or 0,
                    json.dumps(c.get("notes") or {}, ensure_ascii=False),
                    c.get("version") or code,
                ),
            )
            n_chart += 1

    con.commit()
    print(f"曲目 {n_song}，谱面 {n_chart}")
    for game in ("maimai", "chunithm"):
        row = con.execute(
            "SELECT COUNT(*), MIN(const), MAX(const) FROM charts WHERE game=? AND const>0", (game,)
        ).fetchone()
        print(f"  {game}: {row[0]} 张有定数，定数范围 {row[1]} ~ {row[2]}")
    con.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", default="D:/QQNTBOT/_backup/arcade_raw")
    ap.add_argument("--out", default=os.path.join(os.path.dirname(__file__), "data", "arcade.db"))
    a = ap.parse_args()
    build(a.raw, a.out)
