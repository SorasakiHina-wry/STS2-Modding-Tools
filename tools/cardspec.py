#!/usr/bin/env python3
"""Parse and cross-check the Probe design sheets.

Reads three sibling files in design/:
    cards.md      cards      (```card blocks, plus bulk table rows)
    powers.md     buffs      (```power blocks)
    mechanics.md  mechanics  (```mechanic blocks)

The sheets are written for a human, so parsing is deliberately forgiving: Chinese or English
colons, half or full width pipes, missing optional fields, free-form notes.

Usage:
    python tools/cardspec.py -c saria                    # 校验四张表（人读输出）
    python tools/cardspec.py -c saria --json             # 同上，输出 JSON 信封（见 docs/tool-json.md）
    python tools/cardspec.py -c saria --json=issues      # 只要问题清单
    python tools/cardspec.py -c saria --json=summary     # 只要计数
    python tools/cardspec.py -c saria --pending          # 待办条目的完整规格
    python tools/cardspec.py -c saria --changed          # 自上次提交以来的改动
    python tools/cardspec.py cards.md                    # 只校验指定的 cards 表（兄弟表照读）

`--json` 模式下 stdout 只有一个 JSON 对象，退出码语义不变（0 干净 / 1 有问题 / 2 用法错）。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _charpaths import project_from_argv  # noqa: E402
from _jsonio import (  # noqa: E402
    EXIT_ISSUES,
    EXIT_OK,
    SHEET_OF,
    build_envelope,
    emit,
    enable_utf8_stdout,
    filter_issues,
    issue,
    parse_issue_filters,
    parse_json_mode,
    parse_json_out,
    resolve_character,
    usage_error,
)

PROJECT = project_from_argv()

REQUIRED_CARD = ("名称", "稀有度", "基础", "升级")
RARITY = {
    "基础": "Basic", "basic": "Basic",
    "普通": "Common", "common": "Common",
    "罕见": "Uncommon", "uncommon": "Uncommon",
    "稀有": "Rare", "rare": "Rare",
    "先古": "Ancient", "ancient": "Ancient", "远古": "Ancient",
    "无色": "Token", "token": "Token", "特殊": "Token",
}
TARGET = {
    "单体敌人": "AnyEnemy", "敌人": "AnyEnemy", "anyenemy": "AnyEnemy",
    "全体敌人": "AllEnemies", "allenemies": "AllEnemies",
    "随机敌人": "RandomEnemy", "randomenemy": "RandomEnemy",
    "自己": "Self", "自身": "Self", "self": "Self",
    "无": "None", "none": "None",
}
# RelicRarity: None, Starter, Common, Uncommon, Rare, Shop, Event, Ancient
RARITY_RELIC = {
    "初始": "Starter", "starter": "Starter",
    "普通": "Common", "common": "Common",
    "罕见": "Uncommon", "uncommon": "Uncommon",
    "稀有": "Rare", "rare": "Rare",
    "先古": "Ancient", "ancient": "Ancient", "远古": "Ancient",
    "无色": "Token", "token": "Token", "特殊": "Token",
    "商店": "Shop", "shop": "Shop",
    "事件": "Event", "event": "Event",
    "远古": "Ancient", "ancient": "Ancient",
}
# statuses the game already ships - no power definition needed
VANILLA_STATUS = {"易伤", "虚弱", "脆弱", "中毒", "荆棘", "力量", "敏捷", "缓冲", "人工制品", "活力", "能量"}
VANILLA_EN = {"vulnerable", "weak", "frail", "poison", "thorns", "strength", "dexterity", "buffer", "artifact", "vigor", "energy"}

# CardKeyword enum values, and the sheet spellings that map onto them.
CARD_KEYWORDS = {
    "消耗": "Exhaust", "exhaust": "Exhaust",
    "虚无": "Ethereal", "ethereal": "Ethereal",
    "固有": "Innate", "innate": "Innate",
    "不可打出": "Unplayable", "unplayable": "Unplayable",
    "保留": "Retain", "retain": "Retain",
    "永恒": "Eternal", "eternal": "Eternal",
    "sly": "Sly",
}
KEYWORD_FIELD_NAMES = ("词条", "关键词")

DAMAGE_RE = re.compile(r"造成|伤害")
BLOCK_RE = re.compile(r"格挡")
SKILL_HINT_RE = re.compile(r"抽|施加|回复|能量|失去生命|丢弃|消耗")
STATUS_RE = re.compile(r"(?:施加|获得)\s*(\d+)\s*层([^\s|｜，,。.；;、\d与和及并]+)")

# Workflow tags the author puts inside 备注. 已实装 = implemented, leave it alone.
STATUS_TAGS = ("已实装", "待实装", "待修改", "待删除")
TITLE_RE = re.compile(r'\("title"\s*,\s*"([^"]+)"\)')
# cards whose localization is built by a helper, e.g. ProbeCardKit.DamageLoc("Probe Tap")
TITLE_HELPER_RE = re.compile(r'(?:DamageLoc|BlockLoc)\(\s*"([^"]+)"\s*\)')

KV_RE = re.compile(r"^([^:：]{1,8})[:：]\s*(.*)$")
FENCE_RE = re.compile(r"^\s*```+\s*(\w*)\s*$")


# --------------------------------------------------------------------------- generic parsing


def parse_blocks(path: Path, kind: str) -> list[dict]:
    """Parse every ```<kind> fenced block in a markdown file."""
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    blocks: list[dict] = []
    i = 0
    while i < len(lines):
        m = FENCE_RE.match(lines[i])
        if m and (m.group(1) or "").lower() == kind:
            start = i + 1
            j = start
            while j < len(lines) and not FENCE_RE.match(lines[j]):
                j += 1
            raw: dict[str, str] = {}
            for line in lines[start:j]:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                kv = KV_RE.match(line)
                if kv:
                    raw[kv.group(1).strip()] = kv.group(2).strip()
                else:
                    raw["备注"] = (raw.get("备注", "") + " " + line).strip()
            blocks.append({"_raw": raw, "line": start + 1})
            i = j + 1
            continue
        i += 1
    return blocks


def _split_effects(value: str) -> list[str]:
    return [p.strip() for p in re.split(r"[|｜]", value or "") if p.strip()]


def _extract_cost(text: str) -> int | None:
    m = re.search(r"费用\s*(\d+)", text or "")
    return int(m.group(1)) if m else None


def _extract_status(notes: str) -> tuple[str, str]:
    """Split the workflow tag out of 备注 -> (status, remaining notes).

    Tolerates spaces inside the tag ("已 实装") and multiple tags (the most actionable wins:
    待删除 > 待修改 > 待实装 > 已实装), so a half-edited entry is never mistaken for done.
    """
    if not notes:
        return "", ""
    for tag in ("待删除", "待修改", "待实装", "已实装"):
        pattern = r"\s*".join(tag)  # 已实装 -> 已\s*实装
        m = re.search(pattern, notes)
        if m:
            rest = notes[:m.start()] + " " + notes[m.end():]
            # drop any other status tags that were left behind, then tidy separators
            for other in STATUS_TAGS:
                rest = re.sub(r"\s*".join(other), "", rest)
            return tag, rest.strip(" \t：:，,;；。、")
    return "", notes.strip()


KIND_SINGULAR = {"cards": "card", "powers": "power", "relics": "relic", "mechanics": "mechanic"}
SHEET_OF_CARD = SHEET_OF["card"]


def _chunk_kind(chunk: str) -> str:
    """Guess a class's model type from its body - card/power/relic names may collide."""
    if "PowerType" in chunk:
        return "power"
    if "RelicRarity" in chunk:
        return "relic"
    if "CardType" in chunk:
        return "card"
    return ""


CLASS_START_RE = re.compile(
    r"(?m)^(?:public|internal|private)?[ \t]*"
    r"(?:sealed[ \t]+|abstract[ \t]+|static[ \t]+|partial[ \t]+)*class[ \t]+\w+"
)


def _iter_class_chunks(text: str):
    """Yield one chunk per class body. [Pool( only marks cards/relics, so powers need this."""
    starts = [m.start() for m in CLASS_START_RE.finditer(text)]
    if not starts:
        yield text
        return
    for i, start in enumerate(starts):
        end = starts[i + 1] if i + 1 < len(starts) else len(text)
        yield text[start:end]


KIND_ROOTS = (
    ("card", ("CardModel",)),
    ("power", ("PowerModel",)),
    ("relic", ("RelicModel",)),
)


def _class_decls(text: str) -> list[tuple[str, str, int, int]]:
    """(class name, base list, start, end) for every class in a file."""
    out: list[tuple[str, str, int, int]] = []
    starts = [m.start() for m in CLASS_START_RE.finditer(text)]
    for i, start in enumerate(starts):
        end = starts[i + 1] if i + 1 < len(starts) else len(text)
        head = text[start:end]
        brace = head.find("{")
        decl = head[:brace if brace >= 0 else len(head)]
        name_m = re.search(r"class\s+(\w+)", decl)
        if not name_m:
            continue
        bases = decl.split(":", 1)[1] if ":" in decl else ""
        out.append((name_m.group(1), bases, start, end))
    return out


def _resolve_kind(name: str, bases_of: dict[str, str], seen: set[str] | None = None) -> str:
    seen = seen or set()
    if name in seen:
        return ""
    seen.add(name)
    tokens = [t.split("<")[0].strip() for t in re.split(r"[,\s]+", bases_of.get(name, "")) if t.strip()]
    for token in tokens:
        for kind, roots in KIND_ROOTS:
            if any(token.endswith(root) for root in roots):
                return kind
    for token in tokens:
        if token in bases_of:
            kind = _resolve_kind(token, bases_of, seen)
            if kind:
                return kind
    return ""


def scan_code_index(src_dir: Path) -> dict[tuple[str, str], dict]:
    """(kind, title) -> {file, class, description, keywords, breaks} for every model class."""
    if not src_dir.exists():
        return {}
    files = []
    bases_of: dict[str, str] = {}
    for path in src_dir.rglob("*.cs"):
        try:
            text = path.read_text(encoding="utf-8-sig")
        except Exception:
            continue
        decls = _class_decls(text)
        files.append((path, text, decls))
        for name, bases, _s, _e in decls:
            bases_of[name] = bases

    index: dict[tuple[str, str], dict] = {}
    for path, text, decls in files:
        for name, _bases, start, end in decls:
            chunk = text[start:end]
            tm = TITLE_RE.search(chunk) or TITLE_HELPER_RE.search(chunk)
            if not tm:
                continue
            dm = re.search(r'\("description"\s*,\s*"((?:[^"\\]|\\.)*)"\)', chunk)
            kw_idx = chunk.find("CanonicalKeywords")
            index.setdefault((_resolve_kind(name, bases_of), tm.group(1).strip()), {
                "file": str(path.relative_to(src_dir.parent)),
                "class": name,
                "description": dm.group(1) if dm else None,
                "keywords": set(re.findall(r"CardKeyword\.(\w+)", chunk[kw_idx:kw_idx + 400])) if kw_idx >= 0 else set(),
                "breaks": dm.group(1).count("\\n") if dm else 0,
            })
    return index


POWER_REF_RES = (
    re.compile(r"PowerCmd\.(?:Apply|TryApply)<(\w+)>"),
    re.compile(r"GetPower<(\w+)>"),
    re.compile(r"FromPower<(\w+)>"),
    re.compile(r"PowerVar<(\w+)>"),
)


def scan_power_refs(src_dir: Path) -> set[str]:
    """代码里被引用到的 power 类名集合（Apply / GetPower / FromPower / PowerVar）。

    卡面文字不一定写状态原词（原版也这样），所以「有没有被用到」只能看代码引用。
    """
    refs: set[str] = set()
    if not src_dir.exists():
        return refs
    for path in src_dir.rglob("*.cs"):
        try:
            text = path.read_text(encoding="utf-8-sig")
        except Exception:
            continue
        for pattern in POWER_REF_RES:
            refs.update(pattern.findall(text))
    return refs


def scan_code_titles(src_dir: Path) -> dict[str, str]:
    """Map every localization title found in src/**.cs to its file (relative to the project)."""
    titles: dict[str, str] = {}
    for (kind, title), info in scan_code_index(src_dir).items():
        titles.setdefault(title, info["file"])
    return titles


def scan_code_line_breaks(src_dir: Path) -> dict[tuple[str, str], tuple[str, int]]:
    """(kind, title) -> (file, number of line breaks in its description literal)."""
    return {
        key: (info["file"], info["breaks"])
        for key, info in scan_code_index(src_dir).items()
    }


def scan_code_keywords(src_dir: Path) -> dict[tuple[str, str], set[str]]:
    """(kind, title) -> set of CardKeyword names declared by that class."""
    return {key: info["keywords"] for key, info in scan_code_index(src_dir).items()}


def check_keywords(items: list[tuple[str, dict]], code_keywords: dict[tuple[str, str], set[str]]) -> list[dict]:
    """The sheet's 词条 field and the class's CanonicalKeywords must agree."""
    problems: list[dict] = []
    for kind, card in items:
        if kind != "cards":
            continue
        name = card["name"].strip()
        if not name or card.get("status") == "待删除":
            continue
        sheet = set(card.get("keywords") or [])
        # 允许写在基础文案里的行内词条（例如「[消耗]造成…」），与 词条 字段等价
        inline = {"消耗": "Exhaust", "保留": "Retain", "固有": "Innate",
                  "虚无": "Ethereal", "永恒": "Eternal", "不可打出": "Unplayable"}
        for marker, keyword in inline.items():
            if "[" + marker + "]" in str(card.get("base_raw") or ""):
                sheet.add(keyword)
        code = set(code_keywords.get((KIND_SINGULAR[kind], name), set()))
        if sheet == code:
            continue
        where = f"  cards 第 {card['line']} 行 [{name}]"
        where_fields = {"sheet": SHEET_OF["card"], "kind": kind,
                        "entry": name, "line": card["line"]}
        if sheet and not code:
            problems.append(issue(
                "CARD_KEYWORD_MISSING_IN_CODE",
                f"{where}: 设计表写词条 {sorted(sheet)}，但代码里没有 CanonicalKeywords",
                expected=sorted(sheet), actual=[], **where_fields))
        elif code and not sheet:
            problems.append(issue(
                "CARD_KEYWORD_MISSING_IN_SHEET",
                f"{where}: 代码里有词条 {sorted(code)}，设计表没写",
                expected=[], actual=sorted(code), **where_fields))
        else:
            problems.append(issue(
                "CARD_KEYWORD_MISMATCH",
                f"{where}: 词条不一致——设计表 {sorted(sheet)} vs 代码 {sorted(code)}",
                expected=sorted(sheet), actual=sorted(code), **where_fields))
    return problems


LINE_BREAK_TOKEN = "<br>"

# 钙铠 is measured in 层; "点钙铠" is always a typo (normalize_text.py fixes it automatically).
WRONG_UNITS = (("点钙铠", "层钙铠"),)


def check_units(items: list[tuple[str, dict]]) -> list[dict]:
    problems: list[dict] = []
    for kind, item in items:
        name = item["name"].strip()
        if not name or item.get("status") == "待删除":
            continue
        fields = ("base_raw", "upgrade_raw") if kind == "cards" else ("description", "effect")
        for field in fields:
            value = str(item.get(field) or "")
            for wrong, right in WRONG_UNITS:
                if wrong in value:
                    problems.append(issue(
                        "TEXT_WRONG_UNIT",
                        f"  {kind} 第 {item['line']} 行 [{name}]: 「{field}」里的「{wrong}」应写成「{right}」",
                        sheet=SHEET_OF[KIND_SINGULAR[kind]], kind=kind, entry=name,
                        line=item["line"], field=field, expected=right, actual=wrong,
                        hint=f"跑 normalize_text.py -c <角色> 可自动改"))
    return problems


def check_line_breaks(items: list[tuple[str, dict]], code_breaks: dict[tuple[str, str], tuple[str, int]]) -> list[dict]:
    """The sheet writes <br>; the .cs must contain the same number of \\n escapes.

    A card shares one description literal between its base and upgraded versions, so only 基础 is
    compared against the code - but 基础 and 升级 must agree with each other on the break count.
    """
    problems: list[dict] = []
    for kind, item in items:
        name = item["name"].strip()
        if not name or item.get("status") == "待删除":
            continue

        sheet_name = SHEET_OF[KIND_SINGULAR[kind]]
        where_fields = {"sheet": sheet_name, "kind": kind, "entry": name, "line": item["line"]}

        if kind == "cards":
            base_text = str(item.get("base_raw") or "")
            upg_text = str(item.get("upgrade_raw") or "")
            b = base_text.lower().count(LINE_BREAK_TOKEN)
            u = upg_text.lower().count(LINE_BREAK_TOKEN)
            where = f"  {kind} 第 {item['line']} 行 [{name}]"
            if b != u:
                problems.append(issue(
                    "TEXT_LINEBREAK_BASE_UPGRADE_MISMATCH",
                    f"{where}: 基础有 {b} 个 {LINE_BREAK_TOKEN}，升级有 {u} 个（应一致）",
                    field="基础/升级", expected=b, actual=u, **where_fields))
            wanted = b
            text = base_text
        else:
            text = " ".join(str(item.get(key, "")) for key in ("description", "effect"))
            wanted = text.lower().count(LINE_BREAK_TOKEN)

        if wanted == 0:
            continue

        where = f"  {kind} 第 {item['line']} 行 [{name}]"
        key = (KIND_SINGULAR.get(kind, kind), name)
        if key not in code_breaks:
            problems.append(issue(
                "TEXT_LOC_NOT_FOUND",
                f"{where}: 写了 {LINE_BREAK_TOKEN}，但 src 里找不到同名本地化",
                expected=wanted, **where_fields))
            continue
        path, actual = code_breaks[key]
        if actual != wanted:
            problems.append(issue(
                "TEXT_LINEBREAK_CODE_MISMATCH",
                f"{where}: 设计表有 {wanted} 个 {LINE_BREAK_TOKEN}，{path} 里只有 {actual} 个 \\n",
                path=path, expected=wanted, actual=actual, **where_fields))
    return problems


def check_stray_tokens(src_dir: Path) -> list[dict]:
    """<br> must never reach C# - it has to be a real \\n escape there."""
    problems: list[dict] = []
    if not src_dir.exists():
        return problems
    for path in src_dir.rglob("*.cs"):
        try:
            text = path.read_text(encoding="utf-8-sig")
        except Exception:
            continue
        index = text.lower().find(LINE_BREAK_TOKEN)
        if index >= 0:
            problems.append(issue(
                "CODE_STRAY_BR",
                f"  {path.name}: 出现了 {LINE_BREAK_TOKEN}，C# 里必须写成 \\n",
                path=path, line=text.count("\n", 0, index) + 1))
    return problems


def _normalise_type(raw: str, effects: list[str]) -> str:
    r = (raw or "").strip().lower()
    if r in ("攻击", "attack"):
        return "Attack"
    if r in ("技能", "skill"):
        return "Skill"
    if r in ("能力", "power"):
        return "Power"
    joined = " ".join(effects)
    if DAMAGE_RE.search(joined):
        return "Attack"
    if BLOCK_RE.search(joined) or SKILL_HINT_RE.search(joined):
        return "Skill"
    return "Skill"


def _normalise_target(raw: str, card_type: str) -> str:
    r = (raw or "").strip()
    return TARGET.get(r.lower(), TARGET.get(r, "AnyEnemy" if card_type == "Attack" else "Self"))


def _parse_keywords(raw: dict) -> tuple[list[str], list[str]]:
    """Return (recognised CardKeyword names, unrecognised terms) from the 词条 field."""
    text = ""
    for field in KEYWORD_FIELD_NAMES:
        if raw.get(field):
            text = raw[field]
            break
    found: list[str] = []
    unknown: list[str] = []
    for part in re.split(r"[,，、/；;|\s]+", text):
        term = part.strip()
        if not term or term in ("无", "none", "None"):
            continue
        mapped = CARD_KEYWORDS.get(term) or CARD_KEYWORDS.get(term.lower())
        if mapped:
            if mapped not in found:
                found.append(mapped)
        else:
            unknown.append(term)
    return found, unknown


def _build_card(raw: dict, line_no: int) -> dict:
    status, notes = _extract_status(raw.get("备注", ""))
    keywords, unknown_keywords = _parse_keywords(raw)
    card = {
        "name": raw.get("名称", ""),
        "rarity_raw": raw.get("稀有度", ""),
        "type_raw": raw.get("类型", ""),
        "target_raw": raw.get("目标", ""),
        "base_raw": raw.get("基础", ""),
        "upgrade_raw": raw.get("升级", ""),
        "english": raw.get("英文名", ""),
        "notes": notes,
        "status": status,
        "keywords": keywords,
        "unknown_keywords": unknown_keywords,
        "template": (not raw.get("名称", "").strip()) or ("空样板" in notes) or ("空样板" in raw.get("备注", "")),
        "disabled": (raw.get("停用", "").strip() in ("是", "yes", "true", "y"))
                    or (not raw.get("名称", "").strip())
                    or ("空样板" in raw.get("备注", "")),
        "line": line_no,
        "_raw": raw,
    }
    card["rarity"] = RARITY.get(card["rarity_raw"].lower()) or RARITY.get(card["rarity_raw"])
    card["effects_base"] = _split_effects(card["base_raw"])
    card["effects_upgrade"] = _split_effects(card["upgrade_raw"])
    card["cost_base"] = _extract_cost(card["base_raw"])
    card["cost_upgrade"] = _extract_cost(card["upgrade_raw"])
    card["type"] = _normalise_type(card["type_raw"], card["effects_base"])
    card["target"] = _normalise_target(card["target_raw"], card["type"])
    return card


def parse_cards(path: Path) -> list[dict]:
    """Parse ```card blocks plus bulk table rows whose header starts with 名称."""
    cards: list[dict] = []
    if not path.exists():
        return cards

    for block in parse_blocks(path, "card"):
        cards.append(_build_card(block["_raw"], block["line"]))

    lines = path.read_text(encoding="utf-8-sig").splitlines()
    i = 0
    while i < len(lines) - 1:
        if lines[i].lstrip().startswith("|") and "名称" in lines[i]:
            header = [c.strip() for c in lines[i].strip().strip("|").split("|")]
            j = i + 2
            while j < len(lines) and lines[j].lstrip().startswith("|"):
                cells = [c.strip() for c in lines[j].strip().strip("|").split("|")]
                if len(cells) >= 4 and cells[0]:
                    row = dict(zip(header, cells))
                    raw = {
                        "名称": row.get("名称", ""),
                        "稀有度": row.get("稀有度", ""),
                        "基础": row.get("基础", ""),
                        "升级": row.get("升级", ""),
                    }
                    for key in ("类型", "目标", "英文名", "备注"):
                        if row.get(key):
                            raw[key] = row[key]
                    cards.append(_build_card(raw, j + 1))
                j += 1
            i = j
            continue
        i += 1

    return cards


def parse_powers(path: Path) -> list[dict]:
    powers = []
    for b in parse_blocks(path, "power"):
        raw = b["_raw"]
        status, notes = _extract_status(raw.get("备注", ""))
        powers.append({
            "name": raw.get("名称", ""),
            "kind": raw.get("类型", "").strip().lower(),
            "stack": raw.get("叠层", ""),
            "decay": raw.get("衰减", ""),
            "trigger": raw.get("触发", ""),
            "effect": raw.get("效果", ""),
            "description": raw.get("描述", ""),
            "icon": raw.get("图标", ""),
            "notes": notes,
            "status": status,
            "line": b["line"],
            "_raw": raw,
        })
    return powers


def parse_mechanics(path: Path) -> list[dict]:
    mechs = []
    for b in parse_blocks(path, "mechanic"):
        raw = b["_raw"]
        status, notes = _extract_status(raw.get("备注", ""))
        mechs.append({
            "name": raw.get("名称", ""),
            "scope": raw.get("范围", ""),
            "summary": raw.get("一句话", ""),
            "timing": raw.get("时机", ""),
            "details": raw.get("细节", ""),
            "cards": raw.get("涉及", ""),
            "notes": notes,
            "status": status,
            "line": b["line"],
            "_raw": raw,
        })
    return mechs


def parse_relics(path: Path) -> list[dict]:
    relics = []
    for b in parse_blocks(path, "relic"):
        raw = b["_raw"]
        rarity_raw = raw.get("稀有度", "").strip()
        status, notes = _extract_status(raw.get("备注", ""))
        relics.append({
            "name": raw.get("名称", ""),
            "rarity_raw": rarity_raw,
            "rarity": RARITY_RELIC.get(rarity_raw.lower()) or RARITY_RELIC.get(rarity_raw),
            "trigger": raw.get("触发", ""),
            "effect": raw.get("效果", ""),
            "effects": _split_effects(raw.get("效果", "")),
            "description": raw.get("描述", ""),
            "icon": raw.get("图标", ""),
            "notes": notes,
            "status": status,
            "template": (not raw.get("名称", "").strip()) or ("空样板" in notes) or ("空样板" in raw.get("备注", "")),
        "disabled": (raw.get("停用", "").strip() in ("是", "yes", "true", "y"))
                    or (not raw.get("名称", "").strip())
                    or ("空样板" in raw.get("备注", "")),
            "line": b["line"],
            "_raw": raw,
        })
    return relics


# --------------------------------------------------------------------------- validation


def validate_cards(cards: list[dict]) -> tuple[list[dict], list[dict]]:
    problems: list[dict] = []
    infos: list[dict] = []
    seen: dict[str, int] = {}

    for c in cards:
        if c["disabled"] or not c["name"].strip() or c.get("status") == "待删除":
            continue
        where = f"  cards.md 第 {c['line']} 行 [{c['name']}]"
        common = {"sheet": SHEET_OF_CARD, "kind": "cards", "entry": c["name"], "line": c["line"]}
        for field in REQUIRED_CARD:
            if not c["_raw"].get(field):
                problems.append(issue(
                    "CARD_MISSING_FIELD", f"{where}: 缺少必填字段「{field}」",
                    field=field, **common))
        if c["rarity_raw"] and not c["rarity"]:
            problems.append(issue(
                "CARD_RARITY_UNKNOWN",
                f"{where}: 稀有度「{c['rarity_raw']}」无法识别（用 基础/普通/罕见/稀有）",
                field="稀有度", actual=c["rarity_raw"], **common))
        if c["cost_base"] is None and not re.search(r"费用\s*X", c["base_raw"] or "", re.I):
            problems.append(issue(
                "CARD_COST_MISSING", f"{where}: 「基础」里没找到「费用 N」或「费用 X」",
                field="基础", **common))
        if c["unknown_keywords"]:
            problems.append(issue(
                "CARD_KEYWORD_UNKNOWN",
                f"{where}: 无法识别的词条 {c['unknown_keywords']}"
                f"（可用：{'、'.join(sorted(set(CARD_KEYWORDS)))}）",
                field="词条", actual=c["unknown_keywords"], **common))
        seen[c["name"]] = seen.get(c["name"], 0) + 1
        if seen[c["name"]] > 1:
            problems.append(issue(
                "CARD_NAME_DUPLICATE", f"{where}: 卡名重复",
                actual=seen[c["name"]], **common))
        if c["base_raw"] and c["base_raw"] == c["upgrade_raw"]:
            problems.append(issue(
                "CARD_UPGRADE_SAME", f"{where}: 升级前后完全一样（是不是忘了写升级效果？）",
                **common))

    counts: dict[str, int] = {}
    types: dict[str, int] = {}
    for c in cards:
        if c["disabled"] or not c["name"].strip() or c.get("status") == "待删除":
            continue
        if c["rarity"]:
            counts[c["rarity"]] = counts.get(c["rarity"], 0) + 1
        types[c["type"]] = types.get(c["type"], 0) + 1

    # Reward rolls walk upward to the next rarity that still has cards (CardFactory.GetNextAllowedRarity),
    # so a thin single tier is survivable as long as SOME tier still has cards; the crash happens when
    # every non-basic tier is exhausted at once.
    non_basic_total = sum(counts.get(r, 0) for r in ("Common", "Uncommon", "Rare"))
    if non_basic_total < 12:
        problems.append(issue(
            "POOL_TOO_FEW_NON_BASIC",
            f"  卡池: 非基础卡共 {non_basic_total} 张，太少（奖励抽干且上位稀有度也空时会抛异常）",
            sheet=SHEET_OF_CARD, actual=non_basic_total, expected=12))
    for rarity in ("Common", "Uncommon", "Rare"):
        if counts.get(rarity, 0) < 6:
            infos.append(issue(
                "POOL_RARITY_THIN",
                f"卡池: {rarity} 只有 {counts.get(rarity, 0)} 张，建议 ≥6（抽干后奖励会向上串档）",
                sheet=SHEET_OF_CARD, field=rarity, actual=counts.get(rarity, 0), expected=6))
    non_basic: dict[str, int] = {}
    for c in cards:
        if c["disabled"] or not c["name"].strip() or c["rarity"] in ("Basic", None):
            continue
        non_basic[c["type"]] = non_basic.get(c["type"], 0) + 1
    for t, need in (("Attack", 2), ("Skill", 2), ("Power", 1)):
        if non_basic.get(t, 0) < need:
            problems.append(issue(
                "POOL_TOO_FEW_TYPE",
                f"  卡池: 非基础 {t} 只有 {non_basic.get(t, 0)} 张，至少需要 {need} 张（商店五槽会卡死）",
                sheet=SHEET_OF_CARD, field=t, actual=non_basic.get(t, 0), expected=need))
    return problems, infos


def validate_powers(powers: list[dict]) -> list[dict]:
    problems: list[dict] = []
    seen: set[str] = set()
    for p in powers:
        if not p["name"].strip() or p.get("status") == "待删除":
            continue
        where = f"  powers.md 第 {p['line']} 行 [{p['name']}]"
        common = {"sheet": SHEET_OF["power"], "kind": "powers", "entry": p["name"], "line": p["line"]}
        if p["name"] in seen:
            problems.append(issue("POWER_NAME_DUPLICATE", f"{where}: 状态名重复", **common))
        seen.add(p["name"])
        for field in ("类型", "叠层", "效果", "描述"):
            if not p["_raw"].get(field):
                problems.append(issue(
                    "POWER_MISSING_FIELD", f"{where}: 缺少必填字段「{field}」",
                    field=field, **common))
        if p["kind"] and p["kind"] not in ("buff", "debuff"):
            problems.append(issue(
                "POWER_KIND_INVALID", f"{where}: 类型「{p['kind']}」只能是 buff 或 debuff",
                field="类型", actual=p["kind"], **common))
        if p["stack"] and p["stack"] not in ("计数", "单次"):
            problems.append(issue(
                "POWER_STACK_INVALID", f"{where}: 叠层「{p['stack']}」只能是 计数 或 单次",
                field="叠层", actual=p["stack"], **common))
        if p["name"] in VANILLA_STATUS:
            problems.append(issue(
                "POWER_VANILLA_CONFLICT",
                f"{where}: 「{p['name']}」是原版就有的状态，不需要自定义（会冲突）",
                **common))
    return problems


def validate_relics(relics: list[dict]) -> tuple[list[dict], list[dict]]:
    problems: list[dict] = []
    infos: list[dict] = []
    seen: set[str] = set()
    starters = 0
    counts: dict[str, int] = {}

    for r in relics:
        if r["disabled"] or not r["name"].strip() or r.get("status") == "待删除":
            continue
        where = f"  relics.md 第 {r['line']} 行 [{r['name']}]"
        common = {"sheet": SHEET_OF["relic"], "kind": "relics", "entry": r["name"], "line": r["line"]}
        if r["name"] in seen:
            problems.append(issue("RELIC_NAME_DUPLICATE", f"{where}: 遗物名重复", **common))
        seen.add(r["name"])
        for field in ("稀有度", "效果"):
            if not r["_raw"].get(field):
                problems.append(issue(
                    "RELIC_MISSING_FIELD", f"{where}: 缺少必填字段「{field}」",
                    field=field, **common))
        if not r["description"].strip():
            infos.append(issue(
                "RELIC_NO_DESCRIPTION",
                f"{where}: 没写「描述」——玩家看到的文本会退化成「效果」原文",
                field="描述", **common))
        if r["rarity_raw"] and not r["rarity"]:
            problems.append(issue(
                "RELIC_RARITY_UNKNOWN",
                f"{where}: 稀有度「{r['rarity_raw']}」无法识别（初始/普通/罕见/稀有/商店/事件/远古）",
                field="稀有度", actual=r["rarity_raw"], **common))
        if r["rarity"] == "Starter":
            starters += 1
        if r["rarity"]:
            counts[r["rarity"]] = counts.get(r["rarity"], 0) + 1

    if starters == 0:
        infos.append(issue(
            "RELIC_NO_STARTER", "relics.md: 没有「初始」遗物，角色会没有起手遗物",
            sheet=SHEET_OF["relic"]))
    elif starters > 1:
        problems.append(issue(
            "RELIC_MULTIPLE_STARTERS",
            f"  relics.md: 有 {starters} 个「初始」遗物，一个角色只能有 1 个",
            sheet=SHEET_OF["relic"], actual=starters, expected=1))

    for rarity in ("Common", "Uncommon", "Rare"):
        if counts.get(rarity, 0) < 3:
            infos.append(issue(
                "RELIC_RARITY_THIN",
                f"relics.md: {rarity} 只有 {counts.get(rarity, 0)} 个，建议至少 3 个（奖励按档位抽）",
                sheet=SHEET_OF["relic"], field=rarity,
                actual=counts.get(rarity, 0), expected=3))
    return problems, infos


def validate_mechanics(mechs: list[dict]) -> list[dict]:
    problems: list[dict] = []
    seen: set[str] = set()
    for m in mechs:
        if not m["name"].strip() or m.get("status") == "待删除":
            continue
        where = f"  mechanics.md 第 {m['line']} 行 [{m['name']}]"
        common = {"sheet": SHEET_OF["mechanic"], "kind": "mechanics",
                  "entry": m["name"], "line": m["line"]}
        if m["name"] in seen:
            problems.append(issue("MECHANIC_NAME_DUPLICATE", f"{where}: 机制名重复", **common))
        seen.add(m["name"])
        for field in ("范围", "一句话"):
            if not m["_raw"].get(field):
                problems.append(issue(
                    "MECHANIC_MISSING_FIELD", f"{where}: 缺少必填字段「{field}」",
                    field=field, **common))
        if m["scope"] and m["scope"] not in ("关键字", "单卡"):
            problems.append(issue(
                "MECHANIC_SCOPE_INVALID",
                f"{where}: 范围「{m['scope']}」只能是 关键字 或 单卡",
                field="范围", actual=m["scope"], **common))
    return problems


def cross_check(
    cards: list[dict], powers: list[dict], mechs: list[dict], relics: list[dict],
    code_index: dict[tuple[str, str], dict], power_refs: set[str],
) -> tuple[list[dict], list[dict]]:
    """Card/relic text may only reference defined powers; report unused definitions."""
    problems: list[dict] = []
    infos: list[dict] = []
    defined = {p["name"] for p in powers if p["name"].strip()}
    used_mechs: set[str] = set()

    def check_statuses(text: str, where: str, fields: dict) -> None:
        for status in STATUS_RE.findall(text):
            name = status[1].strip()
            if name in VANILLA_STATUS or name.lower() in VANILLA_EN:
                continue
            if name in defined:
                continue
            problems.append(issue(
                "DESIGN_UNDEFINED_STATUS",
                f"{where}: 用到了未定义的「{name}」——请先写进 powers.md，或改用原版状态",
                field="描述", actual=name,
                hint="先在设计表 powers.md 补一条，再写代码", **fields))

    for c in cards:
        if c["disabled"] or not c["name"].strip() or c.get("status") == "待删除":
            continue
        where = f"  cards.md 第 {c['line']} 行 [{c['name']}]"
        fields = {"sheet": SHEET_OF_CARD, "kind": "cards", "entry": c["name"], "line": c["line"]}
        text = " ".join([c["base_raw"], c["upgrade_raw"], c["notes"]])
        check_statuses(text, where, fields)
        for m in mechs:
            if m["name"].strip() and m["name"] in text:
                used_mechs.add(m["name"])

    for r in relics:
        if r["disabled"] or not r["name"].strip() or r.get("status") == "待删除":
            continue
        where = f"  relics.md 第 {r['line']} 行 [{r['name']}]"
        fields = {"sheet": SHEET_OF["relic"], "kind": "relics", "entry": r["name"], "line": r["line"]}
        text = " ".join([r["effect"], r["notes"]])
        check_statuses(text, where, fields)
        for m in mechs:
            if m["name"].strip() and m["name"] in text:
                used_mechs.add(m["name"])

    # 「有没有被用到」看代码引用，不看卡面文字 —— 原版卡面同样可以不写状态原词。
    # 还没写实现的 power（表里有、src 里没有）由状态标记那几个检查负责，这里不重复报。
    for p in powers:
        name = p["name"].strip()
        if not name:
            continue
        info = code_index.get(("power", name))
        if info is None:
            continue
        if info.get("class") and info["class"] in power_refs:
            continue
        infos.append(issue(
            "POWER_UNUSED",
            f"powers.md: 「{name}」还没有任何卡牌或遗物引用",
            sheet=SHEET_OF["power"], kind="powers", entry=name, line=p["line"],
            path=info.get("file"),
            hint=f"代码里没有任何 Apply<{info.get('class')}> / PowerVar<{info.get('class')}> 引用"))
    for m in mechs:
        if m["name"].strip() and m["name"] not in used_mechs:
            infos.append(issue(
                "MECHANIC_UNUSED",
                f"mechanics.md: 机制「{m['name']}」还没有任何卡牌提到（记得在卡牌文本或备注里写出名字）",
                sheet=SHEET_OF["mechanic"], kind="mechanics", entry=m["name"], line=m["line"]))

    return problems, infos


# --------------------------------------------------------------------------- workflow queue


def build_queue(items: list[tuple[str, dict]], code_index: dict[tuple[str, str], dict]) -> tuple[list[dict], list[dict]]:
    """Consistency checks between the workflow tags and the actual source files."""
    problems: list[dict] = []
    infos: list[dict] = []
    for kind, item in items:
        name = item["name"].strip()
        if not name or item.get("disabled"):
            continue
        where = f"  {kind} 第 {item['line']} 行 [{name}]"
        fields = {"sheet": SHEET_OF[KIND_SINGULAR[kind]], "kind": kind,
                  "entry": name, "line": item["line"]}
        status = item.get("status", "")
        info = code_index.get((KIND_SINGULAR.get(kind, kind), name))
        # 机制（mechanic）通常由某个 power 承载：允许用同名 power / card / relic 命中
        if info is None and kind == "mechanics":
            for fallback in ("power", "card", "relic"):
                info = code_index.get((fallback, name))
                if info is not None:
                    break
        in_code = info is not None

        if not status:
            infos.append(issue(
                "ENTRY_NO_STATUS",
                f"{where}: 没有状态标记（{'/'.join(STATUS_TAGS)}）",
                **fields))
        elif status == "已实装" and not in_code:
            problems.append(issue(
                "STATUS_DONE_NOT_IN_CODE",
                f"{where}: 标了「已实装」，但 src 里找不到同名 title",
                actual=status, **fields))
        elif status == "待实装" and in_code:
            problems.append(issue(
                "STATUS_TODO_ALREADY_IN_CODE",
                f"{where}: 标了「待实装」，但 {info['file']} 已存在同名",
                path=info["file"], actual=status, **fields))
        elif status == "待删除" and not in_code:
            infos.append(issue(
                "STATUS_DELETE_ALREADY_GONE",
                f"{where}: 标了「待删除」，代码里已经没有了——这一条可以直接从 md 删掉",
                **fields))
    return problems, infos


def print_queue(items: list[tuple[str, dict]], code_titles: dict[str, str]) -> None:
    printed = False
    for tag in ("待实装", "待修改", "待删除"):
        rows = [(k, i) for k, i in items if i.get("status") == tag and i["name"].strip()]
        if not rows:
            continue
        printed = True
        print(f"\n[{tag}] {len(rows)} 条")
        for kind, item in rows:
            detail = item.get("notes", "")
            target = f" → {code_titles[item['name']]}" if item["name"] in code_titles else ""
            print(f"  - {kind}: {item['name']}（第 {item['line']} 行）{(' · ' + detail) if detail else ''}{target}")
    if printed:
        print()


def _spec_line(kind: str, item: dict) -> str:
    """One compact line containing everything needed to implement the entry."""
    name = item["name"]
    if kind == "cards":
        kws = f" | 词条: {','.join(item['keywords'])}" if item.get("keywords") else ""
        return (f"{name} | {item['rarity'] or '?'} | {item['type']} | {item['target']} | "
                f"基础: {item['base_raw']} | 升级: {item['upgrade_raw']}{kws}"
                + (f" | 备注: {item['notes']}" if item["notes"] else ""))
    if kind == "powers":
        bits = [f"{name}", item["kind"] or "?"]
        for label, key in (("叠层", "stack"), ("衰减", "decay"), ("触发", "trigger"),
                           ("效果", "effect"), ("描述", "description")):
            if item.get(key):
                bits.append(f"{label}: {item[key]}")
        return " | ".join(bits)
    if kind == "mechanics":
        bits = [f"{name}", item["scope"] or "?"]
        for label, key in (("规则", "summary"), ("时机", "timing"), ("细节", "details")):
            if item.get(key):
                bits.append(f"{label}: {item[key]}")
        return " | ".join(bits)
    # relics
    bits = [f"{name}", item["rarity"] or "?"]
    for label, key in (("触发", "trigger"), ("效果", "effect"), ("描述", "description")):
        if item.get(key):
            bits.append(f"{label}: {item[key]}")
    return " | ".join(bits)


def print_pending(items: list[tuple[str, dict]], code_index: dict[tuple[str, str], dict]) -> int:
    """Full specs of everything that still needs work - the only thing worth reading per round."""
    count = 0
    for tag in ("待实装", "待修改", "待删除", ""):
        rows = [(k, i) for k, i in items
                if i.get("status") == tag and i["name"].strip() and not i.get("disabled")]
        if not rows:
            continue
        label = tag or "未标记"
        print(f"\n[{label}] {len(rows)} 条")
        for kind, item in rows:
            info = code_index.get((KIND_SINGULAR.get(kind, kind), item["name"]))
            target = f" → {info['file']}" if info else ""
            print(f"  - {kind}: {_spec_line(kind, item)}{target}")
            count += 1
    if count == 0:
        print("没有待处理的条目（全部已实装）")
    return count


def _blocks_by_name(text: str, kind: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for m in re.finditer(r"```" + kind + r"\s*\n(.*?)```", text, re.S):
        body = m.group(1)
        nm = re.search(r"^名称[:：][ \t]*(.+?)[ \t]*$", body, re.M)
        if nm:
            out[nm.group(1).strip()] = body.strip()
    return out


def _head_text(path: Path) -> str | None:
    """File content as committed in HEAD ('' when the file is new), None if git is unavailable."""
    import subprocess
    try:
        root = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=str(path.parent),
                              capture_output=True, text=True, encoding="utf-8")
        if root.returncode != 0:
            return None
        repo = Path(root.stdout.strip())
        rel = path.resolve().relative_to(repo.resolve()).as_posix()
        show = subprocess.run(["git", "show", f"HEAD:{rel}"], cwd=str(repo),
                              capture_output=True, text=True, encoding="utf-8")
        return show.stdout if show.returncode == 0 else ""
    except Exception:
        return None


CHANGED_SHEETS = (("cards.md", "card"), ("powers.md", "power"),
                  ("mechanics.md", "mechanic"), ("relics.md", "relic"))


def collect_changed(design_dir: Path) -> tuple[dict | None, str | None]:
    """{sheet: {added, modified, removed}}；git 不可用时返回 (None, 提示语)。"""
    result: dict[str, dict] = {}
    for name, kind in CHANGED_SHEETS:
        path = design_dir / name
        if not path.exists():
            continue
        head = _head_text(path)
        if head is None:
            return None, "（不在 git 仓库里，跳过 --changed）"

        old = _blocks_by_name(head, kind)
        new = _blocks_by_name(path.read_text(encoding="utf-8-sig"), kind)
        added = [n for n in new if n not in old]
        removed = [n for n in old if n not in new]
        modified = [n for n in new if n in old and new[n] != old[n]]
        if added or removed or modified:
            result[name] = {"added": added, "modified": modified, "removed": removed}
    return result, None


def print_changed(design_dir: Path, items: list[tuple[str, dict]] | None = None) -> None:
    """Entries added or edited since the last commit - catches untagged edits too.

    With `items` supplied each added/modified entry also prints its full spec line, so a round can be
    handled without opening the design sheets at all.
    """
    spec = {}
    if items:
        spec = {(KIND_SINGULAR.get(kind, kind), item["name"]): (kind, item) for kind, item in items}

    changes, error = collect_changed(design_dir)
    if error:
        print(error)
        return

    total = 0
    for name, kind in CHANGED_SHEETS:
        entry = changes.get(name)
        if not entry:
            continue
        added, modified, removed = entry["added"], entry["modified"], entry["removed"]
        total += len(added) + len(removed) + len(modified)
        print(f"\n{name}")
        for label, rows in (("新增", added), ("修改", modified), ("删除", removed)):
            if rows:
                print(f"  {label}（{len(rows)}）: " + "、".join(rows))
        if spec:
            singular = KIND_SINGULAR.get(kind, kind)
            for label, rows in (("新增", added), ("修改", modified)):
                for entry_name in rows:
                    hit = spec.get((singular, entry_name))
                    if hit:
                        print(f"    {label} {entry_name}: {_spec_line(hit[0], hit[1])}")
                    else:
                        print(f"    {label} {entry_name}: （表里已找不到这一条，可能是改名前后的残留）")
    if total == 0:
        print("设计表自上次提交以来没有变化")


def scan_code_descriptions(src_dir: Path) -> dict[str, tuple[str, str]]:
    """title -> (file, raw description literal) for every class that declares one."""
    out: dict[str, tuple[str, str]] = {}
    if not src_dir.exists():
        return out
    for path in src_dir.rglob("*.cs"):
        try:
            text = path.read_text(encoding="utf-8-sig")
        except Exception:
            continue
        for chunk in text.split("[Pool("):
            tm = TITLE_RE.search(chunk) or TITLE_HELPER_RE.search(chunk)
            if not tm:
                continue
            dm = re.search(r'\("description"\s*,\s*"((?:[^"\\]|\\.)*)"\)', chunk)
            if dm:
                out.setdefault(tm.group(1).strip(), (str(path.relative_to(src_dir.parent)), dm.group(1)))
    return out


def _skeleton(text: str, from_code: bool) -> str:
    """Reduce display text to its wording, dropping numbers/vars/breaks so both sides compare."""
    if from_code:
        # 能量以图标渲染：把 {Energy:energyIcons()} 视作表里写的「N点能量」
        # {IfUpgraded:show:A|B} 在卡面基础版显示 B，比对时取 B
        text = re.sub(r"\{IfUpgraded:show:([^{}|]*)\|([^{}]*)\}", r"\2", text)
        # 任何 {变量:energyIcons()} 都渲染成能量图标，统一视作表里的「N点能量」
        text = re.sub(r"\{[^{}]*:energyIcons\(\)\}", "点能量", text)
        t = re.sub(r"\{[^}]*\}", "", text)
    else:
        t = text
    t = re.sub(r"\[/?[a-zA-Z]+\]", "", t)   # 富文本标记（[gold]/[blue]）不参与比对
    t = re.sub(r"\[(消耗|保留|固有|虚无|永恒|不可打出)\]", "", t)   # 行内词条标记不参与比对
    t = re.sub(r"[|｜]", "，", t)          # 表里用 | 分隔多条效果，牌面用 ，
    t = re.sub(r"<br>", "", t, flags=re.I)
    t = t.replace("\\n", "").replace("\n", "")
    t = re.sub(r"[0-9Xx]", "", t)          # 数值（含 X）两边都忽略
    return re.sub(r"[ \t\u3000]", "", t)


def _effect_part(raw: str) -> str:
    """Drop the leading 「费用N｜」 segment of a card's 基础 field."""
    parts = re.split(r"[|｜]", raw or "", maxsplit=1)
    if len(parts) == 2 and re.search(r"费用", parts[0]):
        return parts[1]
    return raw or ""


def scan_code_descriptions(src_dir: Path) -> dict[tuple[str, str], tuple[str, str]]:
    """(kind, title) -> (file, raw description literal)."""
    return {
        key: (info["file"], info["description"])
        for key, info in scan_code_index(src_dir).items()
        if info["description"]
    }


VAR_NAME_ALIAS = {"DamageVar": "Damage", "BlockVar": "Block", "CardsVar": "Cards",
                  "EnergyVar": "Energy", "RepeatVar": "Repeat", "HpLossVar": "HpLoss"}
VAR_BUILTIN = {"Amount", "energyPrefix", "singleStarIcon", "IfUpgraded", "Name", "ApplierName"}
# 由卡片自己在 AddExtraArgsToDescription 里注入的变量（字符串，可能是空串）
VAR_INJECTED = {"ReturnNote", "HitNote", "InCombat", "OnTable", "IsTargeting", "TargetType", "GainsBlock", "IsOstyAlive"}


def method_body(text: str, method: str) -> list[str]:
    """返回所有名为 ``method`` 的方法体（花括号配对即可，够用）。"""
    bodies: list[str] = []
    for match in re.finditer(rf"\bvoid\s+{re.escape(method)}\s*\(", text):
        start = text.find("{", match.end())
        if start < 0:
            continue
        depth = 0
        for index in range(start, len(text)):
            char = text[index]
            if char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    bodies.append(text[start:index + 1])
                    break
    return bodies


INJECTED_LITERAL_RE = re.compile(r'\.Add\(\s*"(\w+)"')


def injected_names(text: str) -> set[str]:
    """`AddExtraArgsToDescription` 里 `description.Add("Name", ...)` 注入的变量名。

    只扫这个方法体（不是整个类），避免把普通的 `description.Add` 当成变量声明。
    """
    names: set[str] = set()
    for body in method_body(text, "AddExtraArgsToDescription"):
        names.update(INJECTED_LITERAL_RE.findall(body))
    return names


def check_var_names(src_dir: Path) -> list[dict]:
    """描述里出现的 {Var} 必须是同一个类里声明过的 DynamicVar（否则会原样显示成 {Var}）。"""
    problems: list[dict] = []
    for path in sorted(src_dir.rglob("*.cs")):
        text = path.read_text(encoding="utf-8-sig")
        starts = [m.start() for m in CLASS_START_RE.finditer(text)]
        for idx, start in enumerate(starts):
            end = starts[idx + 1] if idx + 1 < len(starts) else len(text)
            chunk = text[start:end]
            title_m = re.search(r'\("title",\s*"([^"]+)"\)', chunk)
            if not title_m:
                continue
            title = title_m.group(1)

            declared: set[str] = set()
            for hit in re.finditer(r"new\s+PowerVar<(\w+)>", chunk):
                declared.add(hit.group(1))
            for hit in re.finditer(r'new\s+(\w+Var)\(\s*"(\w+)"', chunk):
                # 显式命名以变量名本身为准（例如 new EnergyVar("NextTurnEnergy", 2)）
                declared.add(hit.group(2))
            for hit in re.finditer(r"new\s+(DamageVar|BlockVar|CardsVar|EnergyVar|RepeatVar|HpLossVar)\(", chunk):
                declared.add(VAR_NAME_ALIAS[hit.group(1)])
            # 计算型伤害三件套：声明 Base/Extra 后，CalculatedDamage 与 ExtraDamage 都是隐式可用的
            if "CalculationBaseVar(" in chunk:
                declared.add("CalculatedDamage")
            if "ExtraDamageVar(" in chunk:
                declared.add("ExtraDamage")
            if "CalculationBaseVar(" in chunk:
                declared.add("CalculationBase")

            # 卡牌自己在 AddExtraArgsToDescription 里注入的变量（自动识别，不必再手改白名单）
            declared |= injected_names(chunk)

            for desc_m in re.finditer(r'\("(?:description|smartDescription)",\s*"((?:[^"\\]|\\.)*)"\)', chunk):
                body = desc_m.group(1)
                for ph in re.finditer(r"\{([A-Za-z_]\w*)", body):
                    name = ph.group(1)
                    if name in VAR_BUILTIN or name in VAR_INJECTED or name in declared:
                        continue
                    problems.append(issue(
                        "CODE_UNDECLARED_VAR",
                        f"  {path.name} [{title}] 描述里的 {{{name}}} 不是本类声明过的变量",
                        path=path, entry=title, field="description", actual=name,
                        line=text.count("\n", 0, desc_m.start()) + 1))
    return problems


def check_energy_icons(src_dir: Path) -> list[dict]:
    """描述里写「N点能量」时，必须用能量图标占位符，否则卡面会显示文字而不是图标。"""
    problems: list[dict] = []
    desc_re = re.compile(r'\("(?:description|smartDescription)",\s*"((?:[^"\\]|\\.)*)"\)')
    for path in sorted(src_dir.rglob("*.cs")):
        text = path.read_text(encoding="utf-8-sig")
        for m in desc_re.finditer(text):
            body = m.group(1)
            # 只要出现「数字 + 点能量」就说明写成了明文（即使同一句里已经有 energyIcons 占位）
            if not re.search(r"\d+\s*点能量", body):
                continue
            line = text.count("\n", 0, m.start()) + 1
            problems.append(issue(
                "CODE_ENERGY_ICON_MISSING",
                f"  {path.name}:{line} 描述里的「点能量」没有用图标占位"
                f"（应写 {{Energy:energyIcons()}} 或 {{energyPrefix:energyIcons(N)}}）",
                path=path, line=line, field="description"))
    return problems


def check_literal_numbers(items: list[tuple[str, dict]], code_desc: dict[tuple[str, str], tuple[str, str]]) -> list[dict]:
    """代码描述里写死的「N层 / N张 / N点 / N次」必须在设计表文本里出现。

    变量占位（{Damage:diff()} 等）先剔除，所以只会检查硬编码的数字；
    这正是「卡面写 5 层 / 抽 2，设计表改成 9 层 / 抽 1」这类漂移的检测点。
    """
    problems: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for kind, item in items:
        if kind != "cards":
            continue
        name = item["name"].strip()
        if not name or item.get("status") == "待删除":
            continue
        key = ("card", name)
        if key not in code_desc:
            continue
        base = _effect_part(str(item.get("base_raw") or ""))
        up = _effect_part(str(item.get("upgrade_raw") or "")) or base
        design = base + " " + up
        code = re.sub(r"\{[^{}]*\}", "", code_desc[key][1])
        for num, unit in re.findall(r"(\d+)(层|张|点|次)", code):
            token = f"{num}{unit}"
            if token in design:
                continue
            marker = (name, token)
            if marker in seen:
                continue
            seen.add(marker)
            problems.append(issue(
                "TEXT_LITERAL_NUMBER_MISSING",
                f"  cards [{name}]: 代码里的「{token}」在设计表里找不到",
                sheet=SHEET_OF_CARD, kind="cards", entry=name, line=item["line"],
                path=code_desc[key][0], actual=token))
    return problems


def check_text_matches(items: list[tuple[str, dict]], code_desc: dict[tuple[str, str], tuple[str, str]]) -> list[dict]:
    """The card text in the sheet and in C# must be the same sentence (numbers excepted)."""
    problems: list[dict] = []
    for kind, item in items:
        name = item["name"].strip()
        key = (KIND_SINGULAR.get(kind, kind), name)
        if not name or item.get("status") == "待删除" or key not in code_desc:
            continue
        where = f"  {kind} 第 {item['line']} 行 [{name}]"
        path, desc = code_desc[key]
        if kind == "cards":
            sheet = _effect_part(str(item.get("base_raw") or ""))
            field = "基础"
        else:
            sheet = str(item.get("description") or "")
            field = "描述"
            if not sheet.strip():
                continue
            if "{" in sheet:
                # 描述里用了 {3*层数} 这类占位符，无法逐字比对；由实现方（我）人工核对
                continue
        a, b = _skeleton(sheet, from_code=False), _skeleton(desc, from_code=True)
        if a != b:
            problems.append(issue(
                "TEXT_SHAPE_MISMATCH",
                f"{where}: 文本与 {path} 不一致\n"
                f"      设计表: {a}\n"
                f"      代码里: {b}",
                sheet=SHEET_OF[KIND_SINGULAR[kind]], kind=kind, entry=name,
                line=item["line"], field=field, expected=a, actual=b, path=path))
    return problems


DAMAGE_CALL_RE = re.compile(r"DamageCmd\.Attack\(\s*([^),]+)")


def check_damage_source(src_dir: Path) -> list[dict]:
    """卡面显示的伤害与 OnPlay 里真正结算的伤害是否同源（只报 warn）。

    saria 踩过两次：卡面写死 {Damage}，实际按钙铠层数结算 → 显示 10、打 25。

    两条启发式，都收窄到「卡面确实在显示 Damage 变量」才报，避免误报：
      a) 类里用了 `CalculatedDamageVar`，但描述仍用 `{Damage:...}`（应该是 {CalculatedDamage}）；
      b) `DamageCmd.Attack(...)` 的实参不是 `DynamicVars.Damage` / `DynamicVars.CalculatedDamage`。
         例外：描述写成 `{Damage:...}X` 的（X 倍率牌，显示值与结算值本来就都是 6X）；
         以及描述里根本不提 `{Damage}` 的（例如「造成等同于当前格挡的伤害」，本来就没有固定数值）。

    只报 warn，不影响 `ok` / 退出码。
    """
    problems: list[dict] = []
    if not src_dir.exists():
        return problems
    for path in sorted(src_dir.rglob("*.cs")):
        try:
            text = path.read_text(encoding="utf-8-sig")
        except Exception:
            continue
        for name, _bases, start, end in _class_decls(text):
            chunk = text[start:end]
            title_m = TITLE_RE.search(chunk) or TITLE_HELPER_RE.search(chunk)
            if not title_m:
                continue
            title = title_m.group(1).strip()
            desc_m = re.search(r'\("(?:description|smartDescription)",\s*"((?:[^"\\]|\\.)*)"\)', chunk)
            desc = desc_m.group(1) if desc_m else ""
            fields = {"kind": "card", "entry": title, "field": "伤害", "path": path}

            has_calc = "CalculatedDamageVar" in chunk
            uses_damage = bool(re.search(r"\{Damage:", desc))
            uses_calc = "CalculatedDamage" in desc
            if has_calc and uses_damage and not uses_calc:
                problems.append(issue(
                    "CODE_DAMAGE_SOURCE_SUSPECT",
                    f"  {path.name} [{title}]: 用了 CalculatedDamageVar，但描述还在用 {{Damage}}",
                    severity="warn",
                    hint="描述改用 {CalculatedDamage:diff()}，否则卡面显示值与实际结算不同源",
                    **fields))

            # 卡面没在显示 Damage 变量 → 不存在「显示值 vs 结算值」的问题
            if not uses_damage:
                continue
            # X 费（或占位符紧邻 X）的倍率牌：显示值与结算值本来就都是 6X
            is_x_cost = bool(re.search(r"HasEnergyCostX\s*=>\s*true", chunk))
            placeholder_x = bool(re.search(r"\{Damage:[^}]*\}[Xx]", desc))
            if is_x_cost or placeholder_x:
                continue

            for call in DAMAGE_CALL_RE.finditer(chunk):
                arg = call.group(1).strip()
                if arg.startswith("DynamicVars.Damage") or arg.startswith("DynamicVars.CalculatedDamage"):
                    continue
                line = text.count("\n", 0, start + call.start()) + 1
                problems.append(issue(
                    "CODE_DAMAGE_SOURCE_SUSPECT",
                    f"  {path.name}:{line} [{title}]: DamageCmd.Attack 的实参是「{arg}」，不是 DynamicVars.Damage/CalculatedDamage",
                    severity="warn", line=line,
                    hint="确认卡面显示值与此同源（否则会出现显示 10、打 25）",
                    **fields))
    return problems


NUMBER_PHRASE_RE = re.compile(
    r"(失去|获得|施加|给予|抽|造成|回复|丢弃|消耗)\s*(\d+)\s*(层|点|张|次)\s*([^\s|｜，,。;；、\d与和及并]{1,8})"
)


def _number_phrases(text: str) -> list[tuple[str, int, str, str]]:
    """抽出「动词 + 数字 + 单位 + 名词」短语，例如 (失去, 9, 层, 钙铠)。"""
    return [(m.group(1), int(m.group(2)), m.group(3), m.group(4))
            for m in NUMBER_PHRASE_RE.finditer(text or "")]


def check_sheet_numbers(cards: list[dict], powers: list[dict]) -> list[dict]:
    """表 ↔ 表：同一个「动词+单位+名词」在 powers.md 与 cards.md 里的数字要一致。

    只比两边都写了**具体数字**的短语（`{Amount}` 这类占位符天然不参与）。
    判定：card 的「基础」与「升级」里出现过 power 写的那个数字就算一致——
    升级改数值是正常的，只有**两边都对不上**才报 warn。
    重大差异仍由用户判断，所以只是 warn，不影响 ok / 退出码。
    """
    problems: list[dict] = []
    for p in powers:
        name = (p.get("name") or "").strip()
        if not name:
            continue
        power_phrases = _number_phrases(" ".join([str(p.get("description") or ""),
                                                  str(p.get("effect") or "")]))
        if not power_phrases:
            continue
        for c in cards:
            if c["disabled"] or not c["name"].strip():
                continue
            haystack = " ".join([c["name"], c["base_raw"], c["upgrade_raw"],
                                 str(c.get("notes") or "")])
            if name not in haystack:
                continue
            card_phrases = _number_phrases(" ".join([c["base_raw"], c["upgrade_raw"]]))
            by_shape: dict[tuple[str, str, str], set[int]] = {}
            for verb, num, unit, noun in card_phrases:
                by_shape.setdefault((verb, unit, noun), set()).add(num)

            reported: set[tuple[str, str]] = set()
            for p_verb, p_num, p_unit, p_noun in power_phrases:
                numbers = by_shape.get((p_verb, p_unit, p_noun))
                if not numbers or p_num in numbers:
                    continue
                token = f"{p_verb}{p_noun}"
                if token in reported:
                    continue
                reported.add(token)
                shown = "、".join(f"{n}{p_unit}{p_noun}" for n in sorted(numbers))
                problems.append(issue(
                    "POWER_SHEET_NUMBER_MISMATCH",
                    f"  cards.md 第 {c['line']} 行 [{c['name']}]: 卡牌写「{shown}」，"
                    f"powers.md 的「{name}」写「{p_verb}{p_num}{p_unit}{p_noun}」",
                    severity="warn", sheet=SHEET_OF_CARD, kind="cards",
                    entry=c["name"], line=c["line"], field="数字",
                    expected=p_num, actual=sorted(numbers),
                    hint="改其中一份表；同一个阈值建议只在一处写死"))
    return problems


def check_card_stats(design_dir: Path) -> list[dict]:
    """cards.md 顶部的配比表是否过期（与 card_stats.py 的生成结果逐字比对）。"""
    cards_md = design_dir / "cards.md"
    try:
        text = cards_md.read_text(encoding="utf-8")
    except OSError:
        return []
    import card_stats as cstats  # 延迟导入：它按当前 argv 解析角色
    expected = cstats.expected_text(text)
    if expected is None or expected == text:
        return []
    return [issue(
        "CARD_STATS_STALE",
        "  cards.md: 顶部配比表已过期（数量/类型和表里的对不上）",
        sheet=SHEET_OF_CARD, path=cards_md,
        hint="python tools/card_stats.py -c <角色> 刷新")]


def check_sentence_end(items: list[tuple[str, dict]]) -> list[dict]:
    """Every Chinese display sentence must be closed with 。 (English text is exempt)."""
    problems: list[dict] = []
    enders = ("。", "！", "？", "!", "?", "…")
    for kind, item in items:
        name = item["name"].strip()
        if not name or item.get("status") == "待删除":
            continue
        fields = ("base_raw", "upgrade_raw") if kind == "cards" else ("description", "effect")
        for field in fields:
            value = str(item.get(field) or "").strip()
            if not value or not any("\u4e00" <= ch <= "\u9fff" for ch in value):
                continue
            if not value.endswith(enders):
                problems.append(issue(
                    "TEXT_NO_SENTENCE_END",
                    f"  {kind} 第 {item['line']} 行 [{name}]: 「{field}」没有以句号结尾（跑 normalize_text.py）",
                    sheet=SHEET_OF[KIND_SINGULAR[kind]], kind=kind, entry=name,
                    line=item["line"], field=field, actual=value[-8:],
                    hint="python tools/normalize_text.py -c <角色> 会自动补句号"))
    return problems


def inconsistent_names(items: list[tuple[str, dict]], src_dir: Path) -> set[str]:
    """Names whose implementation does NOT yet match the sheet (bad line breaks / keywords)."""
    names: set[str] = set()
    messages = (
        check_line_breaks(items, scan_code_line_breaks(src_dir))
        + check_keywords(items, scan_code_keywords(src_dir))
        + check_text_matches(items, scan_code_descriptions(src_dir))
    )
    for item in messages:
        entry = item.get("entry")
        if entry:
            names.add(entry)
    return names


# --------------------------------------------------------------------------- 校验编排


def run_checks(
    cards: list[dict], powers: list[dict], mechs: list[dict], relics: list[dict], design_dir: Path
) -> tuple[list[dict], list[dict], list[tuple[str, dict]], dict]:
    """跑全部校验，返回 (problems, infos, items, code_index)。

    人读输出和 `--json` 共用这一份，顺序即人读输出的顺序 —— 两边不会漂。
    """
    relic_problems, relic_infos = validate_relics(relics)
    card_problems, card_infos = validate_cards(cards)
    problems = card_problems + validate_powers(powers) + validate_mechanics(mechs) + relic_problems

    # code_index 在 cross_check 之前建好：判断 power「有没有被用到」要看代码引用
    src_dir = design_dir.parent / "src"
    code_index = scan_code_index(src_dir)
    cross_problems, infos = cross_check(cards, powers, mechs, relics,
                                        code_index, scan_power_refs(src_dir))
    problems += cross_problems
    infos += relic_infos
    infos += card_infos

    # ---- workflow queue (已实装 / 待实装 / 待修改 / 待删除) ----
    items: list[tuple[str, dict]] = (
        [("cards", c) for c in cards]
        + [("powers", p) for p in powers]
        + [("mechanics", m) for m in mechs]
        + [("relics", r) for r in relics]
    )
    queue_problems, queue_infos = build_queue(items, code_index)
    problems += queue_problems
    infos += queue_infos

    problems += check_line_breaks(items, scan_code_line_breaks(src_dir))
    problems += check_stray_tokens(src_dir)
    problems += check_keywords(items, scan_code_keywords(src_dir))
    code_desc = scan_code_descriptions(src_dir)
    problems += check_text_matches(items, code_desc)
    problems += check_var_names(src_dir)
    problems += check_energy_icons(src_dir)
    problems += check_literal_numbers(items, code_desc)
    problems += check_sentence_end(items)
    problems += check_units(items)
    problems += check_card_stats(design_dir)
    infos += check_sheet_numbers(cards, powers)
    # warn 级：不挡校验，但会在「提示」里出现
    infos += check_damage_source(src_dir)
    return problems, infos, items, code_index


def _json_pending_buckets(
    active_cards: list[dict], active_powers: list[dict],
    active_mechs: list[dict], active_relics: list[dict], code_index: dict
) -> dict:
    """待办条目（未标已实装）+ 每条的代码落点。"""

    def annotate(kind: str, item: dict) -> dict:
        info = code_index.get((KIND_SINGULAR[kind], item["name"].strip()))
        out = dict(item)
        out["sheet"] = SHEET_OF[KIND_SINGULAR[kind]]
        out["code_file"] = info["file"] if info else None
        return out

    return {
        "cards": [annotate("cards", c) for c in active_cards if c.get("status") != "已实装"],
        "powers": [annotate("powers", p) for p in active_powers if p.get("status") != "已实装"],
        "mechanics": [annotate("mechanics", m) for m in active_mechs if m.get("status") != "已实装"],
        "relics": [annotate("relics", r) for r in active_relics if r.get("status") != "已实装"],
    }


def _public_entry(item: dict) -> dict:
    """去掉 `_raw`（全量 data 里每个字段都已经单独暴露，`_raw` 只是重复一遍原文）。"""
    return {key: value for key, value in item.items() if key != "_raw"}


def run_json(
    mode: str,
    argv: list[str],
    character: str,
    design_dir: Path,
    cards: list[dict],
    powers: list[dict],
    mechs: list[dict],
    relics: list[dict],
    active_cards: list[dict],
    active_powers: list[dict],
    active_mechs: list[dict],
    active_relics: list[dict],
    counts: dict,
    out: Path | None = None,
    only_errors: bool = False,
    codes: set[str] | None = None,
) -> int:
    tool = "cardspec"
    src_dir = design_dir.parent / "src"

    if "--pending" in argv:
        data = _json_pending_buckets(active_cards, active_powers, active_mechs,
                                     active_relics, scan_code_index(src_dir))
        return emit(build_envelope(tool=tool, character=character, command="pending",
                                   issues=[], data=data, counts=counts), out)

    if "--changed" in argv:
        changes, error = collect_changed(design_dir)
        return emit(build_envelope(
            tool=tool, character=character, command="changed", issues=[],
            data={"sheets": changes or {}, "in_git": error is None}, counts=counts), out)

    problems, infos, _items, _code_index = run_checks(cards, powers, mechs, relics, design_dir)
    # 过滤只收窄「展示集」；ok / summary.errors 始终按完整集合算，免得门禁被过滤参数骗过去
    all_issues = problems + infos
    shown = filter_issues(all_issues, only_errors=only_errors, codes=codes)
    data = None
    if mode == "full":
        data = {"cards": [_public_entry(c) for c in active_cards],
                "powers": [_public_entry(p) for p in active_powers],
                "mechanics": [_public_entry(m) for m in active_mechs],
                "relics": [_public_entry(r) for r in active_relics]}
    return emit(build_envelope(
        tool=tool, character=character, command="check",
        issues=all_issues, shown=shown, data=data, counts=counts,
        # summary 模式只给计数：问题清单要么用 --json=issues 拿，要么用 --json 拿全量。
        include_issues=mode != "summary",
    ), out)


# --------------------------------------------------------------------------- main


def main(argv: list[str]) -> int:
    args: list[str] = []
    skip_next = False
    for a in argv[1:]:
        if skip_next:
            skip_next = False
        elif a in ("-c", "--character", "--json-out"):
            skip_next = True
        elif not a.startswith("--"):
            args.append(a)
    json_mode = parse_json_mode(argv)
    json_out = parse_json_out(argv)
    only_errors, codes = parse_issue_filters(argv)
    todo_only = "--todo" in argv
    default_dir = PROJECT / "design"
    cards_path = Path(args[0]) if args else default_dir / "cards.md"
    design_dir = cards_path.parent

    character = ""
    if json_mode:
        enable_utf8_stdout()
        character = resolve_character(argv)
    elif json_out is not None or only_errors or codes:
        usage_error("--json-out / --only-errors / --code 只能和 --json 一起用")

    if not cards_path.exists():
        if json_mode:
            return emit(build_envelope(
                tool="cardspec", character=character, command="check",
                issues=[issue("SHEETS_NOT_FOUND", f"路径不存在：{cards_path}",
                              path=cards_path,
                              hint="用 -c/--character 指定角色（例如 -c saria）")],
                counts={}), json_out)
        raise SystemExit(
            f"路径不存在：{cards_path}"
            f"（角色 {PROJECT.parent.parent.name}；用 -c/--character 指定角色）"
        )

    cards = parse_cards(cards_path)
    powers = parse_powers(design_dir / "powers.md")
    mechs = parse_mechanics(design_dir / "mechanics.md")
    relics = parse_relics(design_dir / "relics.md")

    active_cards = [c for c in cards if not c["disabled"] and c["name"].strip()]
    active_powers = [p for p in powers if p["name"].strip()]
    active_mechs = [m for m in mechs if m["name"].strip()]
    active_relics = [r for r in relics if not r["disabled"] and r["name"].strip()]

    if json_mode:
        return run_json(
            json_mode, argv, character, design_dir, cards, powers, mechs, relics,
            active_cards, active_powers, active_mechs, active_relics,
            counts={"cards": len(active_cards), "powers": len(active_powers),
                    "mechanics": len(active_mechs), "relics": len(active_relics)},
            out=json_out, only_errors=only_errors, codes=codes,
        )

    items_for_modes: list[tuple[str, dict]] = (
        [("cards", c) for c in cards]
        + [("powers", p) for p in powers]
        + [("mechanics", m) for m in mechs]
        + [("relics", r) for r in relics]
    )

    # Cheap modes for the per-round workflow: no full-sheet reading needed.
    if "--pending" in argv:
        print_pending(items_for_modes, scan_code_index(design_dir.parent / "src"))
        return EXIT_OK
    if "--changed" in argv:
        print_changed(design_dir, items_for_modes)
        return EXIT_OK

    print(f"卡牌表: {cards_path}")
    print(f"  解析到 {len(cards)} 条（有效 {len(active_cards)} 张）")
    print(f"状态表: {design_dir / 'powers.md'}  →  {len(active_powers)} 个自定义状态")
    print(f"机制表: {design_dir / 'mechanics.md'}  →  {len(active_mechs)} 个机制")
    print(f"遗物表: {design_dir / 'relics.md'}  →  {len(active_relics)} 个遗物\n")

    counts: dict[str, int] = {}
    types: dict[str, int] = {}
    for c in active_cards:
        counts[c["rarity"] or "?"] = counts.get(c["rarity"] or "?", 0) + 1
        types[c["type"]] = types.get(c["type"], 0) + 1
    print("稀有度: " + "  ".join(f"{r}={counts.get(r, 0)}" for r in ("Basic", "Common", "Uncommon", "Rare", "Token")))
    print("类型  : " + "  ".join(f"{t}={n}" for t, n in sorted(types.items())))

    if active_relics:
        rcounts: dict[str, int] = {}
        for r in active_relics:
            rcounts[r["rarity"] or "?"] = rcounts.get(r["rarity"] or "?", 0) + 1
        print("遗物  : " + "  ".join(f"{k}={v}" for k, v in sorted(rcounts.items())))
    print()

    problems, infos, items, code_index = run_checks(cards, powers, mechs, relics, design_dir)

    print_queue(items, {name: info["file"] for (_k, name), info in code_index.items()})

    for info in infos:
        print(f"提示: {info['message']}")

    if problems:
        print(f"\n发现 {len(problems)} 个问题:")
        for p in problems:
            print(p["message"])
        return EXIT_ISSUES

    if todo_only:
        untouched = sum(1 for _, i in items if i.get("status") == "已实装")
        print(f"\n已实装 {untouched} 条（跳过），其余见上。")
        return EXIT_OK

    print("\n校验通过 ✅")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main(sys.argv))
