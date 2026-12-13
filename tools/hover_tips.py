#!/usr/bin/env python3
"""给卡牌补 ExtraHoverTips：让卡面里提到的状态/能力真的能在详情里悬停查看。

原版做法（Bash.cs）：
    protected override IEnumerable<IHoverTip> ExtraHoverTips =>
        new[] { HoverTipFactory.FromPower<VulnerablePower>() };

脚本按卡牌描述里出现的词推断需要哪些提示：
  * 原版状态（易伤/虚弱/力量/敏捷/活力）→ 固定表（由游戏决定，与角色无关）；
  * 本角色的自定义状态 → 现读 `design/powers.md` 的「名称」与 `src/` 里的
    `("title", ...)`（不再维护手写映射表）；
  * 描述里出现「格挡」→ `HoverTipFactory.Static(StaticHoverTip.Block)`。

卡池类型也现读 `src/**` 里 `: CustomCardPoolModel` 的类名，不假设角色前缀。

插入位置按优先级：`CustomPortraitPath` 之前 → `Localization` 之前 → 类体闭合大括号之前。

    python tools/hover_tips.py -c saria --dry-run
    python tools/hover_tips.py -c saria
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cardspec as cs  # noqa: E402
from _charpaths import character_from_argv, paths  # noqa: E402

CHARACTER = character_from_argv()
PROJECT = paths(CHARACTER).project
SRC_DIR = PROJECT / "src"
CARDS_DIR = SRC_DIR / "Cards"

VANILLA_NS = "MegaCrit.Sts2.Core.Models.Powers"
# 原版状态：关键词 -> 类名
VANILLA_TIPS: dict[str, str] = {
    "易伤": "VulnerablePower",
    "虚弱": "WeakPower",
    "力量": "StrengthPower",
    "敏捷": "DexterityPower",
    "活力": "VigorPower",
}

BLOCK_TIP = "__BLOCK__"
DESC_RE = re.compile(r'\("description"\s*,\s*"((?:[^"\\]|\\.)*)"\)')
POOL_CLASS_RE = re.compile(r"class\s+(\w+)\s*:\s*CustomCardPoolModel")
TITLE_RE = re.compile(r'\("title",\s*"([^"]+)"\)')
ANCHORS = (
    "    public override string? CustomPortraitPath",
    "    public override List<(string, string)>? Localization",
)


def root_namespace() -> str:
    csproj = next(PROJECT.glob("*.csproj"), None)
    if csproj is not None:
        m = re.search(r"<RootNamespace>([^<]+)</RootNamespace>",
                      csproj.read_text(encoding="utf-8"))
        if m:
            return m.group(1).strip()
    return "".join(part.capitalize() for part in re.split(r"[-_]", CHARACTER))


def card_pools() -> list[str]:
    names: list[str] = []
    if SRC_DIR.is_dir():
        for path in SRC_DIR.rglob("*.cs"):
            try:
                names.extend(POOL_CLASS_RE.findall(path.read_text(encoding="utf-8-sig")))
            except OSError:
                continue
    return sorted(set(names))


def build_tip_map() -> dict[str, tuple[str, str]]:
    """关键词 -> (类名, 命名空间)。原版在前，本角色自定义在后。"""
    tips = {keyword: (cls, VANILLA_NS) for keyword, cls in VANILLA_TIPS.items()}
    namespace = f"{root_namespace()}.Powers"
    index = cs.scan_code_index(SRC_DIR)
    for power in cs.parse_powers(PROJECT / "design" / "powers.md"):
        name = (power.get("name") or "").strip()
        if not name:
            continue
        info = index.get(("power", name))
        if info and info.get("class"):
            tips[name] = (info["class"], namespace)
    return tips


def split_classes(text: str, pool_re: re.Pattern[str]) -> list[str]:
    starts = [m.start() for m in pool_re.finditer(text)]
    if not starts:
        return []
    return [text[s:e] for s, e in zip(starts, starts[1:] + [len(text)])]


def needed_tips(chunk: str, tips_map: dict[str, tuple[str, str]]) -> list[tuple[str, str]]:
    """返回 [(类名, 命名空间)]，格挡用 BLOCK_TIP 表示。"""
    text = " ".join(DESC_RE.findall(chunk))
    tips: list[tuple[str, str]] = []
    for keyword, (type_name, namespace) in tips_map.items():
        if keyword in text and all(type_name != t for t, _ns in tips):
            tips.append((type_name, namespace))
    if "格挡" in text:
        tips.append((BLOCK_TIP, ""))
    return tips


def build_override(tips: list[tuple[str, str]]) -> str:
    lines = []
    for type_name, _ns in tips:
        if type_name == BLOCK_TIP:
            lines.append("        HoverTipFactory.Static(StaticHoverTip.Block),")
        else:
            lines.append(f"        HoverTipFactory.FromPower<{type_name}>(),")
    body = "\n".join(lines)
    return (
        "    protected override IEnumerable<IHoverTip> ExtraHoverTips => new IHoverTip[]\n"
        "    {\n"
        f"{body}\n"
        "    };\n"
    )


def class_body_end(chunk: str) -> int:
    """类体闭合大括号的位置。"""
    brace = chunk.find("{")
    if brace < 0:
        return -1
    depth = 0
    for index in range(brace, len(chunk)):
        char = chunk[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return index
    return -1


def insert_override(chunk: str, override: str) -> str | None:
    for anchor in ANCHORS:
        if anchor in chunk:
            return chunk.replace(anchor, override + anchor, 1)
    end = class_body_end(chunk)
    if end < 0:
        return None
    line_start = chunk.rfind("\n", 0, end)
    if line_start < 0:
        return None
    return chunk[:line_start + 1] + override + chunk[line_start + 1:]


def ensure_using(text: str, using: str) -> str:
    if re.search(rf"(?m)^using {re.escape(using)};\s*$", text):
        return text
    uses = list(re.finditer(r"(?m)^using [^\n]+;[ \t]*$", text))
    if not uses:
        return text
    insert_at = uses[-1].end()
    return text[:insert_at] + f"\nusing {using};" + text[insert_at:]


def main(argv: list[str]) -> int:
    # --check 是「只报告」的开关，必须隐含 dry-run，否则 preflight 会写文件
    check = "--check" in argv
    dry_run = "--dry-run" in argv or check
    if not CARDS_DIR.is_dir():
        print(f"还没有卡牌目录（{CARDS_DIR}），跳过 hover_tips 检查。")
        return 2

    pools = card_pools()
    if not pools:
        print(f"还没有 ': CustomCardPoolModel' 卡池类（骨架阶段），跳过 hover_tips 检查。")
        return 2
    pool_re = re.compile(
        r"(?m)^\[Pool\(typeof\((?:%s)\)\)\]\s*$" % "|".join(re.escape(p) for p in pools)
    )

    tips_map = build_tip_map()
    custom_ns = f"{root_namespace()}.Powers"

    preview: list[tuple[str, str, list[str]]] = []
    for path in sorted(CARDS_DIR.glob("*.cs")):
        text = path.read_text(encoding="utf-8-sig")
        chunks = split_classes(text, pool_re)
        if not chunks:
            continue

        file_tips: list[tuple[str, str]] = []
        changed = False
        for chunk in chunks:
            if "ExtraHoverTips" in chunk:
                continue
            tips = needed_tips(chunk, tips_map)
            if not tips:
                continue
            replacement = insert_override(chunk, build_override(tips))
            if replacement is None or replacement == chunk:
                continue
            text = text.replace(chunk, replacement, 1)
            changed = True
            file_tips.extend(tips)
            title = TITLE_RE.search(chunk)
            preview.append((path.name, title.group(1).strip() if title else "?",
                            [t for t, _ns in tips]))

        if not changed:
            continue

        text = ensure_using(text, "System.Collections.Generic")
        text = ensure_using(text, "MegaCrit.Sts2.Core.HoverTips")
        namespaces = {ns for t, ns in file_tips if t != BLOCK_TIP}
        for namespace in sorted(namespaces):
            text = ensure_using(text, namespace)
        if not dry_run:
            path.write_text(text, encoding="utf-8")

    if not preview:
        print(f"卡池：{', '.join(pools)}；共 {len(list(CARDS_DIR.glob('*.cs')))} 个卡牌文件，"
              f"没有需要补的悬停提示。")
        return 0

    if check:
        for file_name, title, tips in preview:
            shown = ", ".join("格挡" if tip == BLOCK_TIP else tip for tip in tips)
            print(f"  {file_name} [{title}] → {shown}")
        print(f"\n{len(preview)} 张卡缺 ExtraHoverTips（--check：只报告）")
        return 1

    for file_name, title, tips in preview:
        shown = ", ".join("格挡" if tip == BLOCK_TIP else tip for tip in tips)
        print(("【预览】" if dry_run else "✔ ") + f"{file_name} [{title}] → {shown}")
    print(f"\n共 {len({n for n, _t, _tips in preview})} 个文件、{len(preview)} 张卡"
          + ("（未写入）" if dry_run else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
