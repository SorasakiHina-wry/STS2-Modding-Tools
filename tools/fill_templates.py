"""把「## 样板」的空卡牌结构补到各稀有度小节末尾，直到填满计划卡牌数。

计划规格默认：基础 4 / 普通 20 / 罕见 35 / 稀有 25；
角色工程里若有 `design/card-quota.json`，则以它为准（键为稀有度中文名）。

每个占位块带标记 `备注：空样板`，`cardspec.py` 与 `card_stats.py` 都会忽略它；
填充是**幂等**的（已存在的占位块也计入槽位，重复运行不会重复添加）。

    python tools/fill_templates.py -c saria --dry-run
    python tools/fill_templates.py -c talulah
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _charpaths import project_from_argv  # noqa: E402
import cardspec as cs  # noqa: E402

PROJECT = project_from_argv()

DEFAULT_QUOTA = {"基础": 4, "普通": 20, "罕见": 35, "稀有": 25}

# 稀有度中文名 -> (cardspec 里的英文键, 小节标题前缀)
RARITIES = [
    ("基础", "Basic", "## 基础"),
    ("普通", "Common", "## 普通"),
    ("罕见", "Uncommon", "## 罕见"),
    ("稀有", "Rare", "## 稀有"),
]

TEMPLATE_MARK = "空样板"

TEMPLATE = """```card
名称: 
稀有度: {rarity}
类型: 
目标: 
基础: 费用N|造成N点伤害。
升级: 费用N|造成N点伤害。
备注：{mark}
```
"""


def load_quota() -> dict[str, int]:
    path = PROJECT / "design" / "card-quota.json"
    if not path.exists():
        return dict(DEFAULT_QUOTA)
    raw = json.loads(path.read_text(encoding="utf-8-sig"))
    quota = {str(k): int(v) for k, v in raw.items()}
    for rarity, count in DEFAULT_QUOTA.items():
        quota.setdefault(rarity, count)
    return quota


def section_end(lines: list[str], prefix: str) -> int:
    """返回该小节最后一行之后的位置（下一个 '## ' 标题处，或文件末尾）。"""
    start = next((i for i, line in enumerate(lines) if line.strip().startswith(prefix)), -1)
    if start < 0:
        raise SystemExit(f"找不到小节标题（前缀）：{prefix}")
    for i in range(start + 1, len(lines)):
        if lines[i].startswith("## "):
            return i
    return len(lines)


def count_slots(text: str) -> dict[str, int]:
    """按稀有度统计**所有** ```card 块（真实卡 + 空样板），用于幂等填充。"""
    counts: dict[str, int] = {}
    for body in re.findall(r"```card\r?\n(.*?)```", text, re.S):
        match = re.search(r"^稀有度[:：]\s*(.+?)\s*$", body, re.M)
        if not match:
            continue
        rarity = match.group(1)
        counts[rarity] = counts.get(rarity, 0) + 1
    return counts


def main(argv: list[str]) -> int:
    dry_run = "--dry-run" in argv
    path = PROJECT / "design" / "cards.md"
    text = path.read_text(encoding="utf-8-sig")
    quota = load_quota()
    existing = count_slots(text)

    lines = text.splitlines()
    added: list[str] = []
    # 从后往前插入，避免前面的插入影响后面的行号
    for zh, key, heading in reversed(RARITIES):
        target = quota.get(zh, 0)
        have = existing.get(zh, 0)
        need = max(0, target - have)
        if need == 0:
            continue
        end = section_end(lines, heading)
        blocks = [TEMPLATE.format(rarity=zh, mark=TEMPLATE_MARK) for _ in range(need)]
        lines[end:end] = blocks
        added.append(f"{zh}: 补 {need} 个空样板（现有 {have}/{target}）")

    if not added:
        print("计划卡牌数已填满，无需补样板")
        return 0

    for line in added:
        print(("【预览】" if dry_run else "✔ ") + line)

    if not dry_run:
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        print("\n已写入 design/cards.md")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
