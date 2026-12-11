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
    python tools/design_check.py -c saria --json          # JSON 信封（见 docs/tool-json.md）
    python tools/design_check.py -c saria --json=summary  # 只要计数
发现差异时退出码 1（只报告，不自动改任何文件）。
"""
from __future__ import annotations

import io
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cardspec as cs  # noqa: E402
from _charpaths import add_character_arg, paths  # noqa: E402
from _jsonio import (  # noqa: E402
    JSON_MODES,
    build_envelope,
    emit,
    enable_utf8_stdout,
    filter_issues,
    issue,
    parse_issue_filters,
    parse_json_out,
    resolve_character,
    usage_error,
)

BLOCK_RE = re.compile(r"```(card|power|relic)\n(.*?)```", re.S)
VAR_RE = re.compile(r"\{[^{}]*\}")
DIGIT_RE = re.compile(r"\d+")
IFUP_RE = re.compile(r"\{IfUpgraded:show:([^|{}]*)\|([^{}]*)\}")

CATEGORY_DIRS = {"card": "Cards", "power": "Powers", "relic": "Relics"}
LABEL_TO_SHEET = {"cards": "cards.md", "powers": "powers.md", "relics": "relics.md"}

# 卡牌自己在 AddExtraArgsToDescription 里注入的变量（运行前自动扫描填充）
INJECTED_NAMES: set[str] = {"ReturnNote", "HitNote"}


def scan_injected_names(project: Path) -> set[str]:
    """扫 src/ 里所有 AddExtraArgsToDescription 的 description.Add("X", ...)。"""
    names: set[str] = set()
    root = project / "src"
    if not root.is_dir():
        return names
    for path in root.rglob("*.cs"):
        try:
            names |= cs.injected_names(path.read_text(encoding="utf-8-sig"))
        except OSError:
            continue
    return names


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
    for name in INJECTED_NAMES:
        text = text.replace("{" + name + "}", "")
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
    parser.add_argument(
        "--json", nargs="?", const="full", default=None,
        help="输出 JSON 信封：--json / --json=issues / --json=summary",
    )
    # 这三个只登记给 argparse 认（真正的解析在 _jsonio，与 cardspec 共用一套）
    parser.add_argument("--json-out", metavar="PATH", default=None,
                        help="同时把信封以 UTF-8 写入该文件")
    parser.add_argument("--only-errors", action="store_true", help="只展示 error 级 issue")
    parser.add_argument("--code", metavar="CODES", default=None,
                        help="只展示指定 code（逗号分隔）")
    args = parser.parse_args()

    json_out = parse_json_out()
    only_errors, codes = parse_issue_filters()

    if args.json is not None:
        if args.json not in JSON_MODES:
            usage_error(f"--json 的值只能是 {'/'.join(JSON_MODES)}，收到「{args.json}」")
        enable_utf8_stdout()
        # 与 cardspec 同一条规则：机器消费者不允许静默落到默认角色
        args.character = resolve_character(sys.argv)
    elif json_out is not None or only_errors or codes:
        usage_error("--json-out / --only-errors / --code 只能和 --json 一起用")

    p = paths(args.character)
    if not p.design.is_dir():
        if args.json is not None:
            return emit(build_envelope(
                tool="design_check", character=args.character, command="check",
                issues=[issue("SHEETS_NOT_FOUND", f"找不到设计表目录：{p.design}",
                              path=p.design, hint="用 -c/--character 指定角色")],
                counts={}), json_out)
        raise SystemExit(f"找不到设计表目录：{p.design}")

    cards = [c for c in design_entries(io.open(p.design / "cards.md", encoding="utf-8").read(), "card")
             if "空样板" not in c.get("备注", "")]
    powers = design_entries(io.open(p.design / "powers.md", encoding="utf-8").read(), "power")
    relics = design_entries(io.open(p.design / "relics.md", encoding="utf-8").read(), "relic")
    code = code_sources(p.project)
    INJECTED_NAMES.update(scan_injected_names(p.project))

    problems: list[dict] = []
    info: list[dict] = []

    def check_category(kind: str, label: str, entries: list[dict[str, str]], compare_desc: bool) -> None:
        design_titles = {e.get("名称", "").strip() for e in entries if e.get("名称")}
        sheet = LABEL_TO_SHEET[label]
        for entry in entries:
            title = entry.get("名称", "").strip()
            if not title:
                continue
            fields = {"sheet": sheet, "kind": label, "entry": title}
            if title not in code[kind]:
                problems.append(issue(
                    "DESIGN_ONLY_ENTRY",
                    f"[{label}] {title}：设计表有条目，代码里找不到 title",
                    hint="要么写实现，要么把这条从设计表删掉", **fields))
                continue
            if not compare_desc:
                continue
            code_desc = code[kind][title]["description"]
            if not code_desc:
                problems.append(issue(
                    "CODE_NO_DESCRIPTION",
                    f"[{label}] {title}：代码里没有 description",
                    field="description", **fields))
                continue
            if kind == "card":
                base = strip_cost(entry.get("基础", ""))
                up = strip_cost(entry.get("升级", "")) or base
                if base and shape(base, False) != shape(code_desc, False):
                    problems.append(issue(
                        "TEXT_SHAPE_MISMATCH",
                        f"[{label}] {title}：基础效果与代码 description 形状不一致",
                        field="基础", expected=base, actual=code_desc, **fields))
                if up and shape(up, True) != shape(code_desc, True):
                    problems.append(issue(
                        "TEXT_SHAPE_MISMATCH",
                        f"[{label}] {title}：升级效果与代码 description 形状不一致",
                        field="升级", expected=up, actual=code_desc, **fields))
            else:
                design_desc = entry.get("描述", "")
                code_smart = code[kind][title]["smartDescription"] or code_desc
                if design_desc and code_smart and shape(design_desc, False) != shape(code_smart, False):
                    problems.append(issue(
                        "TEXT_SHAPE_MISMATCH",
                        f"[{label}] {title}：描述与代码文本形状不一致",
                        field="描述", expected=design_desc, actual=code_smart, **fields))

        for title in sorted(set(code[kind]) - design_titles):
            if any(ch in title for ch in ("+")):
                continue
            info.append(issue(
                "CODE_ONLY_ENTRY",
                f"[{label}] 代码有 title「{title}」，设计表未收录",
                sheet=sheet, kind=label, entry=title))

    check_category("card", "cards", cards, True)
    check_category("power", "powers", powers, True)
    check_category("relic", "relics", relics, False)

    if args.json is not None:
        all_issues = problems + info
        shown = filter_issues(all_issues, only_errors=only_errors, codes=codes)
        return emit(build_envelope(
            tool="design_check", character=args.character, command="check",
            issues=all_issues, shown=shown,
            counts={"cards": len(cards), "powers": len(powers), "relics": len(relics)},
            include_issues=args.json != "summary",
        ), json_out)

    print(f"角色 {args.character}：卡牌 {len(cards)} 条、状态 {len(powers)} 条、遗物 {len(relics)} 条")
    if info:
        print("\n提示（可能正常，例如 token 卡/内部 power）：")
        for item in info:
            print("  " + item["message"])
    if problems:
        print(f"\n发现 {len(problems)} 处可能的不一致：")
        for item in problems:
            print("  " + item["message"])
            if args.verbose and "expected" in item:
                print(f"      设计: {item['expected']}")
                print(f"      代码: {item['actual']}")
        return 1

    print("\n未发现文本层面的不一致。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
