import ast, re
from pathlib import Path
PLUGIN = Path(r"D:\QQNTBOT\apps\AstrBot\data\plugins\astrbot_plugin_furcon\main.py")
SAMPLES = ["/下次展","/近期展","/运势","/群统计","/兽聚help","/哪里下次展","/哪里上次展",
           "/有什么展","/成都哪里下次展","/广州有什么展","/上海下次展在哪",
           "阿灰 下次展","小灰运势","/关心 海洋之泪 09:00","/取消关心",
           "/乱写的指令","今天天气不错"]
text = PLUGIN.read_text(encoding="utf-8")
block = re.search(r"COMMANDS: list\[tuple\[str, re\.Pattern\]\] = \[[\s\S]*?\n\]", text)
entries = []
for elt in ast.parse(block.group(0)).body[0].value.elts:
    entries.append((elt.elts[0].value, elt.elts[1].args[0].value))
print(f"共 {len(entries)} 条规则\n")
for k, r in entries:
    print(f"{k:<12} {r}")
funcs = re.search(r"def match_command[\s\S]*?(?=\nclass )", text).group(0)
# match_command 里会引用一堆顶层常量（CITY_NAMES / PROVINCES / EVENT_TIME_WORDS…）。
# 以前只手工补 CITY_NAMES，插件加常量就得再改一次；这里把所有「字面量常量」
# 一次性抄进执行环境，以后新增常量不用动本脚本。
const_src = []
for _node in ast.parse(text).body:
    if isinstance(_node, ast.Assign) and len(_node.targets) == 1:
        _tgt, _val = _node.targets[0], _node.value
    elif isinstance(_node, ast.AnnAssign):
        _tgt, _val = _node.target, _node.value  # 带类型标注的常量，如 EVENT_TIME_WORDS
    else:
        continue
    if not isinstance(_tgt, ast.Name) or _val is None:
        continue
    try:
        ast.literal_eval(_val)
    except Exception:  # noqa: BLE001 - 非常量（调用/推导式）跳过
        continue
    seg = ast.get_source_segment(text, _node)
    if seg:
        const_src.append(seg)
ns = {"re": re}
exec('NAME_CALL = r"(阿灰|小灰|灰狼)"\nCOMMANDS = [\n'
     + "".join(f"    ({k!r}, re.compile({r!r})),\n" for k, r in entries)
     + "]\n" + "\n".join(const_src) + "\n" + funcs, ns)
match = ns["match_command"]
print("\n=== 样例 ===")
for case in SAMPLES:
    slash = case.lstrip().startswith(("/", "／"))
    body = re.sub(r"^\s*[/／]\s*", "", case).strip()
    k, city = match(body, slash=slash)
    print(f"{case:<22} -> {k or '-':<10} {city}")
