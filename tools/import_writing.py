#!/usr/bin/env python3
"""把 `design/character-writing.md` 里写的文案转成游戏本地化文件。

产出：
  * `assets/localization/zhs/ancients.json` —— 先古之民的对话
  * 控制台打印角色选择界面字段（需要我同步进 C# 的那几项）

    python tools/import_writing.py --dry-run
    python tools/import_writing.py
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _charpaths import character_from_argv, project_from_argv  # noqa: E402

CHARACTER = character_from_argv()
PROJECT = project_from_argv()

ROOT = PROJECT
DOC = ROOT / "design" / "character-writing.md"
OUT = ROOT / "assets" / "localization" / "zhs" / "ancients.json"

CHAR_ID = f"{CHARACTER.upper()}-{CHARACTER.upper()}"
DEFAULT_NEXT = "继续"

TALK_RE = re.compile(r"```talk\r?\n(.*?)```", re.S)
CHAR_RE = re.compile(r"```character\r?\n(.*?)```", re.S)
SPEAKER_RE = re.compile(r"^\[(古|她|钮)\]\s?(.*)$")
HEADER_RE = re.compile(r"^(先古|套号|可重复|角色|攻击动画)\s*[:：]\s*(.*)$")


def parse_character_block(text: str) -> dict[str, str]:
    m = CHAR_RE.search(text)
    if not m:
        return {}
    out: dict[str, str] = {}
    for line in m.group(1).splitlines():
        if not line.strip():
            continue
        key, _, value = line.partition(":")
        out[key.strip()] = value.strip()
    return out


def parse_talk_blocks(text: str) -> tuple[dict[str, str], list[str]]:
    entries: dict[str, str] = {}
    warnings: list[str] = []

    for block in TALK_RE.findall(text):
        header: dict[str, str] = {}
        lines: list[tuple[str, str]] = []

        for raw in block.splitlines():
            line = raw.rstrip()
            if not line.strip():
                continue
            hm = HEADER_RE.match(line)
            if hm and not lines:
                header[hm.group(1)] = hm.group(2).strip()
                continue
            sm = SPEAKER_RE.match(line)
            if sm:
                lines.append((sm.group(1), sm.group(2)))
            elif lines:
                speaker, prev = lines[-1]
                lines[-1] = (speaker, prev + "\n" + line.strip())
            else:
                warnings.append(f"无法解析的行：{line[:40]}")

        ancient = header.get("先古", "").strip()
        set_raw = header.get("套号", "").strip()
        repeat = header.get("可重复", "").strip() == "是"
        if not ancient or not set_raw:
            continue
        if not any(body.strip() for sp, body in lines if sp != "钮"):
            continue  # 空模板，跳过

        who = "firstVisitEver" if set_raw.lower().startswith("firstvisit") else CHAR_ID
        set_index = "0" if who == "firstVisitEver" else set_raw.strip()
        # 注意：可重复标记 "r" 挂在「行号」后面，形如 1-0r / 1-1r（不是 1r-0）
        repeat_suffix = "r" if (repeat and who != "firstVisitEver") else ""

        # [钮] 不是一句台词，而是「上一句说完后按钮上的字」：
        # 键是 {套号}-{上一句的行号}.next，行号只数 [古]/[她]。
        line_no = 0
        for speaker, body in lines:
            body = body.strip("\n")
            if not body.strip():
                continue

            if speaker == "钮":
                if line_no == 0:
                    warnings.append(f"{ancient} 套号{set_index}：[钮] 前面没有台词，已忽略")
                    continue
                if body.strip() == DEFAULT_NEXT:
                    continue
                key = f"{ancient}.talk.{who}.{set_index}-{line_no - 1}{repeat_suffix}.next"
                if key in entries:
                    warnings.append(f"重复的键：{key}")
                entries[key] = body
                continue

            kind = {"古": "ancient", "她": "char"}[speaker]
            key = f"{ancient}.talk.{who}.{set_index}-{line_no}{repeat_suffix}.{kind}"
            if key in entries:
                warnings.append(f"重复的键：{key}")
            entries[key] = body
            line_no += 1

        # 原版 165 套对话里，**每一句非最后台词都带 .next**（没写就是「继续」），
        # 缺了引擎会把原始 key 直接显示在按钮上（比如 ancients.NEOW.talk...）。
        for k in range(line_no - 1):
            key = f"{ancient}.talk.{who}.{set_index}-{k}{repeat_suffix}.next"
            entries.setdefault(key, DEFAULT_NEXT)

    return entries, warnings


def main(argv: list[str]) -> int:
    dry_run = "--dry-run" in argv
    if not DOC.is_file():
        print(f"没有文案源文件：{DOC.relative_to(ROOT)}", file=sys.stderr)
        print("（该角色的 design/character-writing.md 还没写，跳过。）", file=sys.stderr)
        return 0
    text = DOC.read_text(encoding="utf-8")

    info = parse_character_block(text)
    entries, warnings = parse_talk_blocks(text)

    print("角色选择界面字段：")
    for key in ("显示名", "第三人称称呼", "角色描述", "图鉴引语", "事件死亡保护台词"):
        value = info.get(key, "")
        print(f"  {key}: {value if value else '（空）'}")

    print(f"\n先古对话条目：{len(entries)} 条")

    grouped: dict[tuple[str, str], list[str]] = {}
    for key in entries:
        m = re.match(r"^([A-Z_]+)\.talk\.([A-Za-z_]+)\.(\d+)-(\d+)r?\.", key)
        if m:
            grouped.setdefault((m.group(1), m.group(2)), []).append(key)
    for (ancient, who), keys in sorted(grouped.items()):
        sets = sorted({re.match(r"^[A-Z_]+\.talk\.[A-Za-z_]+\.(\d+)-\d+r?\.", k).group(1) for k in keys})
        print(f"  {ancient:<14} {who:<16} 套号 {','.join(sets)}  共 {len(keys)} 行")

    for w in warnings:
        print(f"  ⚠ {w}")

    if dry_run:
        print("\n预览模式，未写入")
        return 0

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(entries, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"\n已写入 {OUT.relative_to(ROOT)}")

    # 生成 C# 数据表：先古 → [(对话序号, 行数, 最后一句是否自带按钮文字)]
    # 行数只数 [古]/[她] 的台词；.next 只是按钮文字，不占行。
    by_ancient: dict[str, dict[int, int]] = {}
    last_next: set[tuple[str, int]] = set()
    for key in entries:
        m = re.match(r"^([A-Z_]+)\.talk\.[A-Za-z_-]+\.(\d+)-(\d+)r?\.(ancient|char)$", key)
        if not m:
            continue
        ancient, set_index, line_no = m.group(1), int(m.group(2)), int(m.group(3))
        by_ancient.setdefault(ancient, {})[set_index] = max(
            by_ancient.get(ancient, {}).get(set_index, 0), line_no + 1
        )
    for key in entries:
        m = re.match(r"^([A-Z_]+)\.talk\.[A-Za-z_-]+\.(\d+)-(\d+)r?\.next$", key)
        if not m:
            continue
        ancient, set_index, line_no = m.group(1), int(m.group(2)), int(m.group(3))
        if by_ancient.get(ancient, {}).get(set_index, 0) == line_no + 1:
            last_next.add((ancient, set_index))

    rows = []
    for ancient in sorted(by_ancient):
        sets = ", ".join(
            f"({idx}, {cnt}, {str((ancient, idx) in last_next).lower()})"
            for idx, cnt in sorted(by_ancient[ancient].items())
        )
        rows.append(f'        ["{ancient}"] = new[] {{ {sets} }},')

    # 命名空间优先取 .csproj 的 RootNamespace，否则按角色名推 PascalCase
    namespace = "".join(part.capitalize() for part in re.split(r"[-_]", CHARACTER))
    csproj = next(ROOT.glob("*.csproj"), None)
    if csproj is not None:
        m = re.search(r"<RootNamespace>([^<]+)</RootNamespace>", csproj.read_text(encoding="utf-8"))
        if m:
            namespace = m.group(1).strip()

    # 类名/文件名：已经存在 *AncientDialogueData.cs 就沿用（saria 是 ProbeAncientDialogueData，
    # 手写代码在引用它）；否则按命名空间生成，避免把 Probe/Saria 带到别的角色。
    existing = sorted((ROOT / "src").rglob("*AncientDialogueData.cs"))
    if len(existing) == 1:
        cs_path, class_name = existing[0], existing[0].stem
    else:
        class_name = f"{namespace}AncientDialogueData"
        cs_path = ROOT / "src" / f"{class_name}.cs"

    cs = (
        "using System.Collections.Generic;\n"
        "\n"
        f"namespace {namespace};\n"
        "\n"
        "/// <summary>由 tools/import_writing.py 生成，不要手改。</summary>\n"
        f"internal static class {class_name}\n"
        "{\n"
        "    /// <summary>先古 ID → (对话序号, 行数, 最后一句是否自带按钮文字)。</summary>\n"
        "    public static readonly Dictionary<string, (int Index, int Lines, bool LastHasNext)[]> Sets = new()\n"
        "    {\n" + "\n".join(rows) + "\n"
        "    };\n"
        "\n"
        f'    public const string CharacterEntry = "{CHAR_ID}";\n'
        "}\n"
    )
    cs_path.write_text(cs, encoding="utf-8")
    print(f"已写入 {cs_path.relative_to(ROOT)}：{len(by_ancient)} 位先古")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
