#!/usr/bin/env python3
"""JSON 输出统一层（tools/ 下带 `--json` 的工具共用）。

约定（详见 docs/tool-json.md）：

* `--json` 时 **stdout 只有一个 JSON 对象**；人类可读的说明一律走 stderr，不许混进 stdout；
* issue 的 `code` 必须先在本文件的 ``CODES`` 里登记，没登记直接 KeyError
  —— 宁可当场炸掉，也不要让未定义的 code 流到调用方；
* issue 的 ``message`` 是人读的那一行原文（保留原来的中文、缩进和换行），
  机器读用 ``sheet`` / ``kind`` / ``entry`` / ``line`` / ``field`` / ``expected`` / ``actual`` /
  ``path`` / ``sel`` 这些结构化字段；
* 路径一律写成工作区相对、正斜杠形式，输出可 diff、可做 golden 测试。

退出码：0 = 没有 error，1 = 有 error，2 = 用法错误，3 = 内部错误。
`--json` 不改变退出码语义，JSON 无论退出码是多少都完整写到 stdout。
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import NoReturn

WORKSPACE = Path(__file__).resolve().parent.parent

SCHEMA = 1

EXIT_OK = 0
EXIT_ISSUES = 1
EXIT_USAGE = 2
EXIT_INTERNAL = 3

SEVERITIES = ("error", "warn", "info")
JSON_MODES = ("full", "issues", "summary")

# --------------------------------------------------------------------------- code 登记表
#
# code -> (默认级别, 说明)。**只增不改**：调用方会按 code 写分流逻辑。
# 顺序即 docs/tool-json.md 里那张表的顺序，按区域分组。

CODES: dict[str, tuple[str, str]] = {
    # ---- 卡牌表 ----
    "CARD_MISSING_FIELD": ("error", "卡牌缺少必填字段（名称/稀有度/基础/升级）"),
    "CARD_RARITY_UNKNOWN": ("error", "卡牌稀有度写法无法识别"),
    "CARD_COST_MISSING": ("error", "「基础」里既没有「费用 N」也没有「费用 X」"),
    "CARD_KEYWORD_UNKNOWN": ("error", "词条字段里有不认识的词条"),
    "CARD_NAME_DUPLICATE": ("error", "卡名重复"),
    "CARD_UPGRADE_SAME": ("error", "升级前后文本完全一样"),
    "CARD_KEYWORD_MISSING_IN_CODE": ("error", "设计表写了词条，代码里没有 CanonicalKeywords"),
    "CARD_KEYWORD_MISSING_IN_SHEET": ("error", "代码里有词条，设计表没写"),
    "CARD_KEYWORD_MISMATCH": ("error", "词条集合不一致（设计表 vs 代码）"),
    # ---- 状态表 ----
    "POWER_MISSING_FIELD": ("error", "状态缺少必填字段（类型/叠层/效果/描述）"),
    "POWER_NAME_DUPLICATE": ("error", "状态名重复"),
    "POWER_KIND_INVALID": ("error", "状态「类型」不是 buff / debuff"),
    "POWER_STACK_INVALID": ("error", "状态「叠层」不是 计数 / 单次"),
    "POWER_VANILLA_CONFLICT": ("error", "自定义状态与原版状态重名"),
    "POWER_UNUSED": ("info", "状态还没有被任何卡牌或遗物引用"),
    # ---- 遗物表 ----
    "RELIC_MISSING_FIELD": ("error", "遗物缺少必填字段（稀有度/效果）"),
    "RELIC_NAME_DUPLICATE": ("error", "遗物名重复"),
    "RELIC_NO_DESCRIPTION": ("info", "遗物没写「描述」，卡面会退化成「效果」原文"),
    "RELIC_RARITY_UNKNOWN": ("error", "遗物稀有度写法无法识别"),
    "RELIC_NO_STARTER": ("info", "没有「初始」遗物"),
    "RELIC_MULTIPLE_STARTERS": ("error", "「初始」遗物多于一个"),
    "RELIC_RARITY_THIN": ("info", "某个稀有度的遗物数量偏少"),
    # ---- 机制表 ----
    "MECHANIC_MISSING_FIELD": ("error", "机制缺少必填字段（范围/一句话）"),
    "MECHANIC_NAME_DUPLICATE": ("error", "机制名重复"),
    "MECHANIC_SCOPE_INVALID": ("error", "机制「范围」不是 关键字 / 单卡"),
    "MECHANIC_UNUSED": ("info", "机制还没有被任何卡牌提到"),
    # ---- 卡池配比 ----
    "POOL_TOO_FEW_NON_BASIC": ("error", "非基础卡总数太少（奖励抽干会抛异常）"),
    "POOL_TOO_FEW_TYPE": ("error", "某个类型的非基础卡太少（商店五槽会卡死）"),
    "POOL_RARITY_THIN": ("info", "某个稀有度的卡偏少"),
    # ---- 设计表 ↔ 代码 ----
    "SHEETS_NOT_FOUND": ("error", "找不到设计表目录或文件（角色名写错，或该角色还没有设计表）"),
    "DESIGN_UNDEFINED_STATUS": ("error", "设计表文本用到了 powers.md 里没定义的层数状态"),
    "DESIGN_ONLY_ENTRY": ("error", "设计表有条目，代码里找不到同名 title"),
    "CODE_ONLY_ENTRY": ("info", "代码里有 title，设计表未收录"),
    "CODE_NO_DESCRIPTION": ("error", "代码里没有 description"),
    # ---- 工作流标记 ----
    "ENTRY_NO_STATUS": ("info", "条目没有写状态标记"),
    "STATUS_DONE_NOT_IN_CODE": ("error", "标了「已实装」，但 src 里找不到同名 title"),
    "STATUS_TODO_ALREADY_IN_CODE": ("error", "标了「待实装」，但代码里已经有同名"),
    "STATUS_DELETE_ALREADY_GONE": ("info", "标了「待删除」，代码里已经没有了"),
    # ---- 文本 ----
    "TEXT_WRONG_UNIT": ("error", "单位写错（点钙铠 → 层钙铠）"),
    "TEXT_NO_SENTENCE_END": ("error", "中文句子没有以句号/问号/感叹号结尾"),
    "TEXT_LINEBREAK_BASE_UPGRADE_MISMATCH": ("error", "基础与升级的 <br> 数量不一致"),
    "TEXT_LINEBREAK_CODE_MISMATCH": ("error", "设计表与代码的换行数量不一致"),
    "TEXT_LOC_NOT_FOUND": ("error", "设计表写了 <br>，但 src 里找不到同名本地化"),
    "TEXT_SHAPE_MISMATCH": ("error", "设计表与代码在忽略数字/占位后文本不一致"),
    "TEXT_LITERAL_NUMBER_MISSING": ("error", "代码里写死的「N层/N张/N点/N次」在设计表里找不到"),
    # ---- 代码侧 ----
    "CODE_STRAY_BR": ("error", "C# 里出现了 <br>，必须写成 \\n"),
    "CODE_UNDECLARED_VAR": ("error", "描述里的 {Var} 不是本类声明过的变量"),
    "CODE_ENERGY_ICON_MISSING": ("error", "描述里的「N点能量」没有用能量图标占位"),
}

_KIND_SINGULAR = {
    "cards": "card", "card": "card",
    "powers": "power", "power": "power",
    "relics": "relic", "relic": "relic",
    "mechanics": "mechanic", "mechanic": "mechanic",
}

SHEET_OF = {"card": "cards.md", "power": "powers.md",
            "relic": "relics.md", "mechanic": "mechanics.md"}


# --------------------------------------------------------------------------- 小工具


def enable_utf8_stdout() -> None:
    """强制 stdout/stderr 走 UTF-8。

    Windows 下从 pwsh 直接跑 Python 时 stdout 默认是 cp936，中文 JSON 会被错解码；
    统一在这里改一次，所有工具受益。
    """
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
        except (AttributeError, ValueError):
            pass


def rel(path) -> str:
    """工作区相对路径（正斜杠）；工作区外则给绝对路径。"""
    p = Path(path)
    try:
        return p.resolve().relative_to(WORKSPACE).as_posix()
    except ValueError:
        return p.resolve().as_posix()


def singular(kind: str) -> str:
    return _KIND_SINGULAR.get(kind, kind)


def usage_error(message: str) -> NoReturn:
    print(f"用法错误：{message}", file=sys.stderr)
    sys.exit(EXIT_USAGE)


# --------------------------------------------------------------------------- issue / 信封


def issue(
    code: str,
    message: str,
    *,
    severity: str | None = None,
    sheet: str | None = None,
    kind: str | None = None,
    entry: str | None = None,
    line: int | None = None,
    field: str | None = None,
    expected=None,
    actual=None,
    path=None,
    hint: str | None = None,
) -> dict:
    """构造一个 issue。``message`` 保持人读原文，其余字段给机器用。"""
    if code not in CODES:
        raise KeyError(f"未登记的 issue code: {code}（先加到 tools/_jsonio.py 的 CODES）")
    default_severity, _desc = CODES[code]
    severity = severity or default_severity
    if severity not in SEVERITIES:
        raise ValueError(f"未知级别 {severity!r}")

    kind_singular = singular(kind) if kind else None
    out: dict = {"code": code, "severity": severity, "message": message}
    if sheet:
        out["sheet"] = sheet
    if kind_singular:
        out["kind"] = kind_singular
    if entry:
        out["entry"] = entry
    if line is not None:
        out["line"] = line
    if field:
        out["field"] = field
    if path is not None:
        out["path"] = rel(path)
    if expected is not None:
        out["expected"] = expected
    if actual is not None:
        out["actual"] = actual
    if hint:
        out["hint"] = hint
    if sheet and kind_singular and entry:
        out["sel"] = f"{sheet}#{kind_singular}:{entry}"
    return out


def severity_counts(issues: list[dict]) -> dict[str, int]:
    counts = {name: 0 for name in SEVERITIES}
    for item in issues:
        counts[item["severity"]] = counts.get(item["severity"], 0) + 1
    return counts


def build_envelope(
    *,
    tool: str,
    character: str,
    command: str,
    issues: list[dict],
    data=None,
    changed=None,
    artifacts=None,
    counts: dict | None = None,
    include_issues: bool = True,
) -> dict:
    issues = list(issues)
    by_severity = severity_counts(issues)
    summary: dict = dict(counts or {})
    summary["issues"] = len(issues)
    summary["errors"] = by_severity["error"]
    summary["warnings"] = by_severity["warn"]
    summary["infos"] = by_severity["info"]

    envelope: dict = {
        "schema": SCHEMA,
        "tool": tool,
        "character": character,
        "command": command,
        "ok": by_severity["error"] == 0,
        "summary": summary,
    }
    if include_issues:
        envelope["issues"] = issues
    if data is not None:
        envelope["data"] = data
    if changed is not None:
        envelope["changed"] = changed
    if artifacts is not None:
        envelope["artifacts"] = artifacts
    return envelope


def exit_code_for(envelope: dict) -> int:
    return EXIT_OK if envelope.get("ok") else EXIT_ISSUES


def emit(envelope: dict) -> int:
    """把信封写到 stdout，返回对应退出码。"""
    enable_utf8_stdout()
    print(json.dumps(envelope, ensure_ascii=False, indent=2))
    return exit_code_for(envelope)


# --------------------------------------------------------------------------- 参数约定


def explicit_character(argv: list[str] | None = None) -> str | None:
    """命令行里显式写了 -c/--character 才返回；否则 None（不回落到默认值）。"""
    args = list(sys.argv[1:] if argv is None else argv)
    for index, token in enumerate(args):
        if token in ("-c", "--character") and index + 1 < len(args):
            return args[index + 1]
        if token.startswith("--character="):
            return token.split("=", 1)[1]
    return None


def resolve_character(argv: list[str] | None = None) -> str:
    """`--json` 模式下取角色：命令行优先，其次 STS2_CHARACTER，绝不静默默认。

    理由：工作区里同时有多个角色仓库，机器消费者拿到「我以为是 talulah，其实是 saria」
    的结果比报错危险得多。
    """
    name = explicit_character(argv) or os.environ.get("STS2_CHARACTER")
    if name:
        return name
    usage_error(
        "--json 模式必须显式指定角色：-c <角色>，或设置环境变量 STS2_CHARACTER"
    )


def parse_json_mode(argv: list[str] | None = None) -> str | None:
    """解析 --json / --json=full|issues|summary；没有该参数返回 None。"""
    args = list(sys.argv[1:] if argv is None else argv)
    mode = None
    for token in args:
        if token == "--json":
            mode = "full"
        elif token.startswith("--json="):
            value = token.split("=", 1)[1].strip().lower()
            if value not in JSON_MODES:
                usage_error(f"--json 的值只能是 {'/'.join(JSON_MODES)}，收到「{value}」")
            mode = value
    return mode


# --------------------------------------------------------------------------- 自查入口


def main(argv: list[str]) -> int:
    if "--codes" in argv:
        print("| code | 默认级别 | 说明 |")
        print("|---|---|---|")
        for code, (severity, desc) in CODES.items():
            print(f"| `{code}` | {severity} | {desc} |")
        return EXIT_OK
    print("用法：python tools/_jsonio.py --codes   # 打印 issue code 表（markdown）")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main(sys.argv))
