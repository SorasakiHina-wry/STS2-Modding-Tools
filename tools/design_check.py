#!/usr/bin/env python3
"""设计表 ↔ 代码 一致性检查（只报告，不修改任何文件）。

检查内容：
  1. 设计表条目在代码里找不到对应 title（分 Card / Power / Relic 三类）；
  2. 代码里存在、设计表未收录的 title（孤儿类）；
  3. 卡牌「基础 / 升级」效果文本与代码 description 的形状是否一致
     （数字与变量占位统一抹成 #，`<br>` 视作换行，忽略空白）；
  4. 状态（power）描述文本同样做形状比对。

用法：
    python tools/design_check.py -c saria
    python tools/design_check.py -c saria --verbose
发现差异时退出码 1（只报告，不自动改任何文件）。
"""
from __future__ import annotations

import io
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _charpaths import add_character_arg, paths  # noqa: E402

BLOCK_RE = re.compile(r"```(card|power|relic)\n(.*?)```", re.S)
VAR_RE = re.compile(r"\{[^{}]*\}")
DIGIT_RE = re.compile(r"\d+")
IFUP_RE = re.compile(r"\{IfUpgraded:show:([^|{}]*)\|([^{}]*)\}")

CATEGORY_DIRS = {"card": "Cards", "power": "Powers", "relic": "Relics"}


def design_entries(text: str, kind: str) -> list[dict[str, str]]:
    entries: list[dict[str, str]] = []
    for block_kind, body in BLOCK_RE.findall(text):
        if block_kind != kind:
            continue
        fields: dict[str, str] = {}
        for line in body.splitlines():
            match = re.match(r"^([^:：]+)[:：]\s*(.*)$", line.strip())
            if match:
                fields[match.group(1).strip()] = match.group(2).strip()
        if fields.get("名称"):
            entries.append(fields)
    return entries


def shape(text: str, upgraded: bool) -> str:
    def unpick(match: re.Match[str]) -> str:
        # 约定：{IfUpgraded:show:升级|基础}
        return match.group(1) if upgraded else match.group(2)

    text = IFUP_RE.sub(unpick, text)
    text = text.replace("{ReturnNote}", "")
    text = text.replace("{HitNote}", "")
    # 能量占位（energyIcons）会渲染成图标，设计表写成「N点能量」，统一成 #点能量
    text = re.sub(r"\{[^{}]*:energyIcons\(\)\}", "#点能量", text)
    text = text.replace("<br>", "\n")
    text = re.sub(r"\[[^\]]*\]", "", text)   # 去掉 [gold] / [消耗] 之类的富文本与词条标记
    text = VAR_RE.sub("#", text)
    text = DIGIT_RE.sub("#", text)
    text = text.replace("\\n", "\n")
    return re.sub(r"\s+", "", text)


def strip_cost(effect: str) -> str:
    return effect.split("|", 1)[1] if "|" in effect else effect


def class_blocks(text: str):
    """按 `class X` 切块，返回 [(类名, 块文本)]。"""
    starts = [m.start() for m in re.finditer(r"\bclass\s+(\w+)", text)]
    names = [m.group(1) for m in re.finditer(r"\bclass\s+(\w+)", text)]
    blocks = []
    for index, start in enumerate(starts):
        end = starts[index + 1] if index + 1 < len(starts) else len(text)
        blocks.append((names[index], text[start:end]))
    return blocks


def code_sources(project: Path) -> dict[str, dict[str, dict[str, str]]]:
    """category -> title -> {file, description, smartDescription}。"""
    result: dict[str, dict[str, dict[str, str]]] = {"card": {}, "power": {}, "relic": {}}
    for category, folder in CATEGORY_DIRS.items():
        root = project / "src" / folder
        if not root.is_dir():
            continue
        for path in root.rglob("*.cs"):
            text = io.open(path, encoding="utf-8").read()
            for class_name, block in class_blocks(text):
                title_match = re.search(r'\("title",\s*"([^"]+)"\)', block)
                if not title_match:
                    continue
                desc = re.search(r'\("description",\s*"((?:[^"\\]|\\.)*)"\)', block)
                smart = re.search(r'\("smartDescription",\s*"((?:[^"\\]|\\.)*)"\)', block)
                result[category][title_match.group(1)] = {
                    "class": class_name,
                    "file": path.name,
                    "description": desc.group(1) if desc else "",
                    "smartDescription": smart.group(1) if smart else "",
                }
    return result


def main() -> int:
    parser = add_character_arg()
    parser.add_argument("--verbose", action="store_true", help="打印差异双方的原文")
    args = parser.parse_args()
    p = paths(args.character)
    if not p.design.is_dir():
        raise SystemExit(f"找不到设计表目录：{p.design}")

    cards = [c for c in design_entries(io.open(p.design / "cards.md", encoding="utf-8").read(), "card")
             if "空样板" not in c.get("备注", "")]
    powers = design_entries(io.open(p.design / "powers.md", encoding="utf-8").read(), "power")
    relics = design_entries(io.open(p.design / "relics.md", encoding="utf-8").read(), "relic")
    code = code_sources(p.project)

    problems: list[str] = []
    info: list[str] = []

    def check_category(kind: str, label: str, entries: list[dict[str, str]], compare_desc: bool) -> None:
        design_titles = {e.get("名称", "").strip() for e in entries if e.get("名称")}
        for entry in entries:
            title = entry.get("名称", "").strip()
            if not title:
                continue
            if title not in code[kind]:
                problems.append(f"[{label}] {title}：设计表有条目，代码里找不到 title")
                continue
            if not compare_desc:
                continue
            code_desc = code[kind][title]["description"]
            if not code_desc:
                problems.append(f"[{label}] {title}：代码里没有 description")
                continue
            if kind == "card":
                base = strip_cost(entry.get("基础", ""))
                up = strip_cost(entry.get("升级", "")) or base
                if base and shape(base, False) != shape(code_desc, False):
                    problems.append(f"[{label}] {title}：基础效果与代码 description 形状不一致")
                    if args.verbose:
                        problems.append(f"    设计: {base}")
                        problems.append(f"    代码: {code_desc}")
                if up and shape(up, True) != shape(code_desc, True):
                    problems.append(f"[{label}] {title}：升级效果与代码 description 形状不一致")
                    if args.verbose:
                        problems.append(f"    设计: {up}")
                        problems.append(f"    代码: {code_desc}")
            else:
                design_desc = entry.get("描述", "")
                code_smart = code[kind][title]["smartDescription"] or code_desc
                if design_desc and code_smart and shape(design_desc, False) != shape(code_smart, False):
                    problems.append(f"[{label}] {title}：描述与代码文本形状不一致")
                    if args.verbose:
                        problems.append(f"    设计: {design_desc}")
                        problems.append(f"    代码: {code_smart}")

        for title in sorted(set(code[kind]) - design_titles):
            if any(ch in title for ch in ("+")):
                continue
            info.append(f"[{label}] 代码有 title「{title}」，设计表未收录")

    check_category("card", "cards", cards, True)
    check_category("power", "powers", powers, True)
    check_category("relic", "relics", relics, False)

    print(f"角色 {args.character}：卡牌 {len(cards)} 条、状态 {len(powers)} 条、遗物 {len(relics)} 条")
    if info:
        print("\n提示（可能正常，例如 token 卡/内部 power）：")
        for line in info:
            print("  " + line)
    if problems:
        print(f"\n发现 {len(problems)} 处可能的不一致：")
        for line in problems:
            print("  " + line)
        return 1

    print("\n未发现文本层面的不一致。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
