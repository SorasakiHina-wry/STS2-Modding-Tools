#!/usr/bin/env python3
"""统计 design/cards.md 里各稀有度 × 各类型的卡牌数量，并把结果写回文档。

写回位置：`## 当前配比` 下的 `<!-- card-stats:begin -->` / `<!-- card-stats:end -->` 之间。
每次运行都会整段重写，所以不要在标记之间手写内容。

如果在 `design/card-quota.json` 里写了各稀有度的**目标张数**，表格会多出「目标 / 差」两列，
并在表格下方给出完成度；没有该文件时行为与此前一致（只统计、不比较目标）。

    python tools/card_stats.py            # 统计并写回
    python tools/card_stats.py --check    # 只检查，不写入（文档过期时返回码 1）
    python tools/card_stats.py --print    # 只打印
"""
from __future__ import annotations

import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _charpaths import project_from_argv  # noqa: E402

PROJECT = project_from_argv()

DOC = PROJECT / "design" / "cards.md"
QUOTA = PROJECT / "design" / "card-quota.json"

BEGIN = "<!-- card-stats:begin 由 tools/card_stats.py 自动生成，不要手改 -->"
END = "<!-- card-stats:end -->"

CARD_RE = re.compile(r"```card\r?\n(.*?)```", re.S)
FIELD_RE = re.compile(r"^([^:：]+)[:：]\s*(.*)$")

RARITY_ORDER = ["基础", "普通", "罕见", "稀有", "先古", "无色", "其他"]
TYPE_ORDER = ["攻击", "技能", "能力", "状态", "诅咒"]

# 硬性下限（只有非基础牌参与）
MIN_PER_RARITY = 6
MIN_TYPE = {"攻击": 2, "技能": 2, "能力": 1}


def load_quota() -> dict[str, int]:
    """读取 design/card-quota.json（可选）：{"基础": 4, "普通": 20, ...}。"""
    if not QUOTA.exists():
        return {}
    import json

    raw = json.loads(QUOTA.read_text(encoding="utf-8-sig"))
    return {str(k): int(v) for k, v in raw.items()}


def parse_cards(text: str) -> list[dict[str, str]]:
    cards = []
    for body in CARD_RE.findall(text):
        fields: dict[str, str] = {}
        for line in body.splitlines():
            m = FIELD_RE.match(line.strip())
            if m:
                fields[m.group(1).strip()] = m.group(2).strip()
        if not fields.get("名称") or "空样板" in fields.get("备注", ""):
            continue
        cards.append(fields)
    return cards


def build_table(cards: list[dict[str, str]], quotas: dict[str, int] | None = None) -> tuple[str, bool]:
    """返回（markdown 片段, 是否满足硬性下限）。"""
    counts: Counter[tuple[str, str]] = Counter()
    for card in cards:
        counts[(card.get("稀有度", ""), card.get("类型", ""))] += 1

    quotas = quotas or {}
    rarities = [r for r in RARITY_ORDER if any(k[0] == r for k in counts) or r in quotas]
    for r in sorted({k[0] for k in counts}):
        if r not in rarities:
            rarities.append(r)

    types = [t for t in TYPE_ORDER if any(k[1] == t for k in counts)]
    for t in sorted({k[1] for k in counts}):
        if t not in types:
            types.append(t)
    if not types:  # 还没有任何卡：仍然显示三列，便于对照目标
        types = ["攻击", "技能", "能力"]

    if quotas:
        head = "| 稀有度 | " + " | ".join(types) + " | 合计 | 目标 | 差 |"
        sep = "|---|" + "---|" * (len(types) + 1) + "---|---|"
    else:
        head = "| 稀有度 | " + " | ".join(types) + " | 合计 |"
        sep = "|---|" + "---|" * (len(types) + 1)
    lines = [head, sep]

    row_totals = Counter()
    col_totals = Counter()
    grand = 0
    for rarity in rarities:
        cells = []
        row_total = 0
        for typ in types:
            n = counts[(rarity, typ)]
            row_total += n
            col_totals[typ] += n
            cells.append(str(n) if n else "")
        row_totals[rarity] = row_total
        grand += row_total
        row = f"| {rarity} | " + " | ".join(cells) + f" | {row_total} |"
        if quotas:
            target = quotas.get(rarity, 0)
            gap = target - row_total
            row += f" {target or ''} | {('+' + str(-gap)) if gap < 0 else (gap if gap > 0 else '')} |"
        lines.append(row)

    total_row = "| **合计** | " + " | ".join(str(col_totals[t]) for t in types) + f" | **{grand}** |"
    if quotas:
        target_total = sum(quotas.values())
        total_row += f" {target_total} | {target_total - grand if target_total != grand else ''} |"
    lines.append(total_row)

    # 硬性下限检查（基础牌不计入各稀有度）
    problems = []
    for rarity in ("普通", "罕见", "稀有"):
        n = row_totals.get(rarity, 0)
        if n < MIN_PER_RARITY:
            problems.append(f"{rarity} 只有 {n} 张（需要 ≥{MIN_PER_RARITY}）")
    non_basic = Counter()
    for card in cards:
        if card.get("稀有度") != "基础":
            non_basic[card.get("类型", "")] += 1
    for typ, need in MIN_TYPE.items():
        if non_basic.get(typ, 0) < need:
            problems.append(f"非基础{typ} 只有 {non_basic.get(typ, 0)} 张（需要 ≥{need}）")

    note = ""
    if quotas:
        parts = []
        for rarity, target in quotas.items():
            done = row_totals.get(rarity, 0)
            if done >= target:
                parts.append(f"{rarity} {done}/{target} ✓")
            else:
                parts.append(f"{rarity} {done}/{target}（还差 {target - done}）")
        done_total = sum(row_totals.get(r, 0) for r in quotas)
        target_total = sum(quotas.values())
        note += "目标配比：" + "；".join(parts) + f"。总计 {done_total}/{target_total}。\n\n"

    note += "硬性下限：Common/Uncommon/Rare 各 ≥6；非基础牌里 攻击 ≥2、技能 ≥2、能力 ≥1。"
    if problems:
        note += "**未满足：** " + "；".join(problems)
    else:
        note += "**已满足。**"

    body = "\n".join(lines) + "\n\n" + note + "\n"
    return body, not problems


def expected_text(text: str) -> str | None:
    """把 cards.md 全文里的配比块换成「当前应有的内容」；缺少标记时返回 None。"""
    if BEGIN not in text or END not in text:
        return None
    cards = parse_cards(text)
    table, _ok = build_table(cards, load_quota())
    return re.sub(
        re.escape(BEGIN) + r".*?" + re.escape(END),
        BEGIN + "\n\n" + table + "\n" + END,
        text,
        count=1,
        flags=re.S,
    )


def main(argv: list[str]) -> int:
    text = DOC.read_text(encoding="utf-8")
    cards = parse_cards(text)
    table, ok = build_table(cards, load_quota())

    if "--print" in argv:
        print(f"卡牌总数（不含空样板）：{len(cards)}\n")
        print(table)
        return 0 if ok else 1

    new_text = expected_text(text)
    if new_text is None:
        # 骨架阶段的角色可能还没放配比块：这不是「过期」，检查类调用应视为跳过
        message = f"没有配比表标记，跳过（需要的话在 design/cards.md 里放：\n  {BEGIN}\n  {END}）"
        if "--check" in argv or "--check-table" in argv:
            print(message)
            return 0
        raise SystemExit(message)

    if "--check" in argv or "--check-table" in argv:
        if new_text != text:
            print("配比表已过期，运行 tools/card_stats.py 更新")
            return 1
        print(f"配比表最新（共 {len(cards)} 张）")
        if "--check-table" in argv:
            # --check-table 只回答「表是不是最新的」，不把配额不足算成失败
            return 0
        return 0 if ok else 1

    if new_text != text:
        DOC.write_text(new_text, encoding="utf-8")
        print(f"已更新配比表（共 {len(cards)} 张）")
    else:
        print(f"配比表无变化（共 {len(cards)} 张）")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
