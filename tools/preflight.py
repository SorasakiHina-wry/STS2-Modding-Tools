#!/usr/bin/env python3
"""收尾自检（只读）：把 5 个「呈现一致性」检查串成一条命令。

这里只查**不影响结算、但会攒着**的东西；`cardspec` 负责「表对不对」，
本脚本负责「表与代码的呈现是否一致」。

默认只打印清单、**退出 0**；加 `--strict` 时有漂移才以 1 退出（方便脚本化判断）。
刻意不接进 `package.ps1`：这些都不该阻断发版。

    python tools/preflight.py -c saria
    python tools/preflight.py -c saria --strict
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _charpaths import add_character_arg, paths  # noqa: E402

TOOLS = Path(__file__).resolve().parent

# (标签, 脚本, 参数, 怎么修)
CHECKS = (
    ("非末句换行", "fix_sentence_breaks.py", ["--check"],
     "python tools/fix_sentence_breaks.py -c {c} --apply"),
    ("悬停提示", "hover_tips.py", ["--check"],
     "python tools/hover_tips.py -c {c}"),
    ("高亮词条", "gold_tags.py", ["--check"],
     "python tools/gold_tags.py -c {c}"),
    ("配比表", "card_stats.py", ["--check-table"],
     "python tools/card_stats.py -c {c}"),
    ("卡牌排序", "sort_cards.py", ["--check"],
     "python tools/sort_cards.py -c {c}"),
)


def run(script: str, args: list[str]) -> tuple[int, str]:
    proc = subprocess.run(
        [sys.executable, str(TOOLS / script), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def main(argv: list[str]) -> int:
    parser = add_character_arg()
    parser.add_argument("--strict", action="store_true",
                        help="有漂移时以 1 退出（默认只打印清单、退出 0）")
    args = parser.parse_args(argv[1:])
    character = args.character

    design = paths(character).design
    if not (design / "cards.md").is_file():
        print(f"[preflight] 找不到设计表：{design / 'cards.md'}", file=sys.stderr)
        return 2

    print(f"[preflight] {character}")
    drift: list[tuple[str, str, str]] = []
    errors: list[tuple[str, str]] = []
    skipped: list[str] = []

    for label, script, flags, fix in CHECKS:
        code, output = run(script, ["-c", character, *flags])
        if code == 0:
            print(f"  OK    {label}")
            continue
        if code == 2 and "Traceback (most recent call last)" not in output:
            print(f"  跳过  {label}（还不具备检查条件）")
            skipped.append(label)
            continue
        if code == 1 and "Traceback (most recent call last)" not in output:
            print(f"  漂移  {label}")
            drift.append((label, output, fix.format(c=character)))
            continue
        print(f"  出错  {label}（exit {code}）")
        errors.append((label, output))

    for label, output, fix in drift:
        print(f"\n--- {label} ---")
        for line in output.strip().splitlines():
            print(f"    {line}")
        print(f"    修法：{fix}")

    for label, output in errors:
        print(f"\n--- {label}（脚本自己失败了）---")
        for line in output.strip().splitlines()[-6:]:
            print(f"    {line}")

    total = len(CHECKS)
    ok = total - len(drift) - len(errors) - len(skipped)
    summary = f"\n共 {total} 项：{ok} 通过、{len(drift)} 有漂移、{len(errors)} 出错"
    if skipped:
        summary += f"、{len(skipped)} 跳过"
    print(summary)
    if not drift and not errors:
        print("呈现层面没有发现漂移。")
        return 0
    if args.strict:
        print("（--strict：以非 0 退出）")
        return 1
    print("（默认只提示；要让它非 0 退出请加 --strict）")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
