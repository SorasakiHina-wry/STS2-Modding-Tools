"""Ensure every non-final sentence in cards.md has <br> after the period, and sync code \\n breaks.

Usage:
    python tools/fix_sentence_breaks.py -c saria --dry-run
    python tools/fix_sentence_breaks.py -c saria --apply
"""
from __future__ import annotations

import io
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _charpaths import add_character_arg, paths  # noqa: E402
from cardspec import scan_code_descriptions  # noqa: E402

BLOCK_RE = re.compile(r"```card\n(.*?)```", re.S)
SENT_END = "。！？!?"


def split_sentences(text: str) -> list[str]:
    out, buf = [], ""
    for ch in text:
        buf += ch
        if ch in SENT_END:
            out.append(buf)
            buf = ""
    if buf:
        out.append(buf)
    return out


def fix_design(text: str) -> tuple[str, int]:
    parts = re.split(r"(<br>)", text, flags=re.I)
    changed = 0
    rebuilt = []
    for part in parts:
        if part.lower() == "<br>":
            rebuilt.append(part)
            continue
        sents = split_sentences(part)
        for i, sent in enumerate(sents):
            rebuilt.append(sent)
            if i != len(sents) - 1 and sent and sent[-1] in SENT_END:
                rebuilt.append("<br>")
                changed += 1
    return "".join(rebuilt), changed


def add_breaks(desc: str, want: int) -> str:
    """Insert C# `\\n` after sentence ends until the literal has `want` breaks."""
    out = desc
    for _ in range(want):
        have = out.count("\\n")
        if have >= want:
            break
        positions = [m.end() for m in re.finditer(r"[。！？!?]", out)]
        if len(positions) <= have:
            break
        pos = positions[have]
        if out[pos:pos + 2] == "\\n":
            break
        out = out[:pos] + "\\n" + out[pos:]
    return out


def main() -> int:
    parser = add_character_arg()
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--check", action="store_true",
                        help="只报告是否有漂移：有则退出 1（供 tools/preflight.py 调用）")
    args = parser.parse_args()
    apply = args.apply and not args.dry_run and not args.check
    p = paths(args.character)
    cards_md = p.design / "cards.md"
    md = io.open(cards_md, encoding="utf-8").read()

    design_changes: list[tuple[str, str, str]] = []
    blocks: list[str] = []
    wanted: dict[str, int] = {}

    for block in BLOCK_RE.findall(md):
        name_m = re.search(r"名称[:：]\s*(\S+)", block)
        if not name_m:
            blocks.append(block)
            continue
        name = name_m.group(1)
        new_block = block
        for field in ("基础", "升级"):
            m = re.search(rf"({field}[:：]\s*)([^\n]*)", new_block)
            if not m:
                continue
            raw = m.group(2)
            cost, effect = (raw.split("|", 1) + [""])[:2] if "|" in raw else ("", raw)
            fixed, n = fix_design(effect)
            if n:
                design_changes.append((name, field, fixed))
                new_block = new_block.replace(raw, (cost + "|" if "|" in raw else "") + fixed)
        blocks.append(new_block)
        base = re.search(r"基础[:：]\s*([^\n]*)", new_block)
        if base:
            effect = base.group(1).split("|", 1)[-1]
            wanted[name] = len(re.findall(r"<br>", effect, flags=re.I))

    if design_changes:
        print(f"设计表需要补 <br>：{len(design_changes)} 处")
        for name, field, fixed in design_changes:
            print(f"  [{name}] {field}: {fixed}")
    else:
        print("设计表：所有非尾句都已有 <br>")

    if apply and design_changes:
        it = iter(blocks)
        md_new = BLOCK_RE.sub(lambda _m: "```card\n" + next(it) + "```", md)
        io.open(cards_md, "w", encoding="utf-8", newline="\r\n").write(md_new)
        print("已写入 cards.md")

    # ---- 代码侧：用 cardspec 的扫描结果定位每个 title 的 description ----
    src = p.project / "src"
    code_desc = scan_code_descriptions(src)
    code_changes = []
    for (kind, title), (file_name, desc) in code_desc.items():
        if kind != "card" or title not in wanted:
            continue
        want = wanted[title]
        have = desc.count("\\n")
        if have >= want:
            continue
        new_desc = add_breaks(desc, want)
        if new_desc != desc:
            code_changes.append((file_name, title, have, want, new_desc))

    if code_changes:
        print(f"\n代码需要补 \\n：{len(code_changes)} 处")
        for file_name, title, have, want, new_desc in code_changes:
            print(f"  {file_name} [{title}] {have} -> {want}")
            if not apply:
                print(f"      {new_desc}")
    else:
        print("\n代码：无需修改")

    if args.check:
        print("（--check：只报告，不写文件）")
        return 1 if (design_changes or code_changes) else 0

    if apply and code_changes:
        by_file: dict[str, list[tuple[str, str]]] = {}
        for file_name, title, _h, _w, new_desc in code_changes:
            by_file.setdefault(file_name, []).append((title, new_desc))
        missing: list[str] = []
        written = 0
        for file_name, entries in by_file.items():
            # scan_code_descriptions() 给的是相对**工程**的路径（src\Cards\X.cs），
            # 以前拿它当 rglob 的 pattern，带分隔符永远匹配不到。
            path = p.project / file_name
            if not path.is_file():
                fallback = next((src / "Cards").rglob(Path(file_name).name), None)
                path = fallback
            if path is None or not path.is_file():
                print(f"  !! 找不到 {file_name}")
                missing.append(file_name)
                continue
            text = io.open(path, encoding="utf-8").read()
            for title, new_desc in entries:
                idx = text.find(f'("title", "{title}")')
                start = text.rfind("class ", 0, idx)
                end = text.find("\n}\n", start)
                block = text[start:end]
                desc_m = re.search(r'\("description",\s*"((?:[^"\\]|\\.)*)"\)', block)
                if not desc_m:
                    continue
                old_lit = desc_m.group(0)
                new_lit = old_lit.replace(desc_m.group(1), new_desc)
                text = text[:start] + block.replace(old_lit, new_lit) + text[end:]
            io.open(path, "w", encoding="utf-8", newline="\r\n").write(text)
            written += 1
        if written:
            print(f"\n已写入 .cs（{written} 个文件）")
        if missing:
            print(f"\n代码侧有 {len(missing)} 个文件没写成，未完成：")
            for name in missing:
                print(f"  - {name}")
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
