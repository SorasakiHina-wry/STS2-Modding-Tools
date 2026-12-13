#!/usr/bin/env python3
"""Housekeeping for the design sheets.

    python tools/prune.py            # remove every block tagged 待删除
     Default: remove blocks tagged 待删除
    --retag: 给「代码里已存在、但设计表还没写状态」的条目补 已实装
    --retag --force: 连 待实装/待修改 也翻成 已实装（跳过仍不一致的条目）

    python tools/prune.py --retag          # 保守：只补未标记
    python tools/prune.py --retag --force  # 强制：待实装/待修改 -> 已实装
    python tools/prune.py --dry-run

Run --retag *after* the code is built, and only for entries you actually implemented.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _charpaths import project_from_argv  # noqa: E402
import cardspec as cs  # noqa: E402
import tag_status as ts  # noqa: E402

PROJECT = project_from_argv()

DESIGN_FILES = ("cards.md", "relics.md", "powers.md", "mechanics.md")
DONE_TAGS = ("待实装", "待修改")


NOTE_LINE_RE = re.compile(r"(?m)^(备注[:：][ \t]*)(.*)$")


def _add_status(body: str, status: str) -> str:
    """把 status 写进条目的 备注（已有备注就追加，没有就补一行）。"""
    m = NOTE_LINE_RE.search(body)
    if m:
        rest = m.group(2).strip()
        line = m.group(1) + (status if not rest else f"{rest} {status}")
        return body[:m.start()] + line + body[m.end():]
    return body.rstrip("\n") + f"\n备注: {status}\n"


def process(
    path: Path, titles: dict[str, str], retag: bool, dry_run: bool, blocked: set[str],
    clean_notes: bool = False, force: bool = False,
) -> list[str]:
    if not path.exists():
        return []
    text = path.read_text(encoding="utf-8-sig")
    log: list[str] = []

    def repl(match: re.Match) -> str:
        body = match.group(2)
        name_m = ts.NAME_RE.search(body)
        name = name_m.group(1).strip() if name_m else ""

        if "待删除" in body:
            log.append(f"{path.name}: 删除 [{name}]")
            return ""

        if clean_notes:
            stripped = re.sub(r"(已实装)[ \t]*[（(][^）)\n]*[）)]", r"\1", body)
            if stripped != body:
                log.append(f"{path.name}: {name} 去掉已实装后的括号说明")
                return f"```{match.group(1)}\n{stripped}```"

        if retag and name and name in titles:
            has_todo = any(tag in body for tag in DONE_TAGS)
            has_status = any(tag in body for tag in cs.STATUS_TAGS)
            if has_todo and force:
                if name in blocked:
                    log.append(f"{path.name}: {name} 实现与描述仍不一致，保持标签不动")
                    return match.group(0)
                new_body = body
                for tag in DONE_TAGS:
                    new_body = new_body.replace(tag, "已实装")
                # 去掉紧跟标签的中文括号说明，例如「待修改（修改了牌效数值）」->「已实装」
                new_body = re.sub(r"(已实装)[ \t]*[（(][^）)\n]*[）)]", r"\1", new_body)
                if new_body != body:
                    log.append(f"{path.name}: {name} 待实装/待修改 -> 已实装（--force）")
                    return f"```{match.group(1)}\n{new_body}```"
                return match.group(0)
            if has_todo:
                which = "/".join(tag for tag in DONE_TAGS if tag in body)
                log.append(f"{path.name}: {name} 标记未完成（{which}），保持不动；确认后可加 --force")
                return match.group(0)
            if not has_status:
                if name in blocked:
                    log.append(f"{path.name}: {name} 实现与描述仍不一致，保持无标记")
                    return match.group(0)
                new_body = _add_status(body, "已实装")
                if new_body != body:
                    log.append(f"{path.name}: {name} 补标记 -> 已实装")
                    return f"```{match.group(1)}\n{new_body}```"

        return match.group(0)

    new_text = ts.BLOCK_RE.sub(repl, text)
    if new_text != text and not dry_run:
        # collapse runs of blank lines left behind by removed blocks
        new_text = re.sub(r"\n{3,}", "\n\n", new_text)
        path.write_text(new_text, encoding="utf-8")
    return log


def main(argv: list[str]) -> int:
    dry_run = "--dry-run" in argv
    retag = "--retag" in argv
    force = "--force" in argv
    clean_notes = "--clean-notes" in argv
    design_dir = PROJECT / "design"
    src_dir = design_dir.parent / "src"
    titles = cs.scan_code_titles(src_dir)

    # Only flip a tag when the code actually matches the sheet: same line breaks and same keywords.
    items: list[tuple[str, dict]] = (
        [("cards", c) for c in cs.parse_cards(design_dir / "cards.md")]
        + [("powers", p) for p in cs.parse_powers(design_dir / "powers.md")]
        + [("relics", r) for r in cs.parse_relics(design_dir / "relics.md")]
        + [("mechanics", m) for m in cs.parse_mechanics(design_dir / "mechanics.md")]
    )
    blocked = cs.inconsistent_names(items, src_dir)

    logs: list[str] = []
    for name in DESIGN_FILES:
        logs += process(design_dir / name, titles, retag, dry_run, blocked, clean_notes, force)

    for line in logs:
        print(("【预览】" if dry_run else "✔ ") + line)
    print(f"\n共 {len(logs)} 项" + ("（未写入）" if dry_run else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
