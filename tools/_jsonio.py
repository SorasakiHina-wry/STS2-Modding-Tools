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
import re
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
    "CARD_STATS_STALE": ("error", "cards.md 顶部配比表过期（跑 card_stats.py 刷新）"),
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
    "POWER_SHEET_NUMBER_MISMATCH": ("warn", "powers.md 与 cards.md 对同一动作写的数字不一致"),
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
    "CODE_DAMAGE_SOURCE_SUSPECT": ("warn", "卡面显示的伤害可能与实际结算不同源"),
    # ---- 构建产物 ----
    "ASSETS_NOT_FOUND": ("error", "找不到 PCK 的输入目录（assets/）"),
    "PCK_OUT_OF_DATE": ("error", "PCK 不存在或输入已变化，需要重建"),
    "PCK_BUILD_FAILED": ("error", "PCK 构建失败"),
    # ---- 素材清单（resources/ ↔ 派生 ↔ 游戏目录）----
    "ASSET_SOURCE_NEW": ("error", "resources/ 里有清单未记录的新文件"),
    "ASSET_SOURCE_CHANGED": ("error", "resources/ 里的文件内容变了，清单未更新"),
    "ASSET_SOURCE_REMOVED": ("error", "清单里有、resources/ 里已删除的文件"),
    "ASSET_DERIVED_STALE": ("error", "派生图需要重建（输入变了但没跑 --apply）"),
    "ASSET_DEPLOY_MISSING": ("error", "游戏目录缺少该素材"),
    "ASSET_DEPLOY_STALE": ("error", "游戏目录里的该素材过期"),
    "ASSET_DEPLOY_EXTRA": ("error", "游戏目录里有没有来源的孤立素材"),
    # ---- 发版一致性 ----
    "RELEASE_MANIFEST_MISSING": ("error", "读不到 mod_manifest.json 的 version"),
    "RELEASE_VERSION_MISMATCH": ("error", "manifest 版本号与 --expect 不一致"),
    "RELEASE_GIT_UNAVAILABLE": ("error", "角色目录不是 git 仓库或读不到 HEAD"),
    "RELEASE_TAG_MISSING": ("error", "找不到 vX.Y.Z 的 git tag"),
    "RELEASE_TAG_NOT_HEAD": ("error", "git tag 没有指向 HEAD"),
    "RELEASE_WORKTREE_DIRTY": ("error", "工作区有未提交改动（build/ 产物不算）"),
    "RELEASE_ZIP_MISSING": ("error", "找不到 dist/<角色>-<版本>.zip"),
    "RELEASE_ZIP_PCK_MISSING": ("error", "zip 里没有角色的 PCK"),
    "RELEASE_ZIP_PCK_MISMATCH": ("error", "zip 内 PCK 与 build/<角色>.pck 不一致"),
    "RELEASE_ZIP_MANIFEST_MISSING": ("error", "zip 里没有 mod_manifest.json"),
    "RELEASE_ZIP_MANIFEST_MISMATCH": ("error", "zip 内 manifest 版本与期望不一致"),
    "RELEASE_PCK_MISSING": ("error", "找不到 build/<角色>.pck"),
    "RELEASE_PCK_STALE": ("error", "PCK 与 assets/ 的内容哈希不一致（改了没重建）"),
    "RELEASE_PENDING_ENTRIES": ("error", "设计表里还有待实装/待修改/待删除 条目"),
    "RELEASE_UNMARKED_ENTRIES": ("warn", "有条目没写状态标记（不挡发版）"),
    "RELEASE_NOT_PUSHED": ("info", "本地提交未推送 / 没有上游分支"),
    "RELEASE_WORKSHOP_STALE": ("warn", "工坊工作区里的产物与 build/ 不一致"),
    "RELEASE_WORKSHOP_MISSING": ("info", "没有工坊工作区"),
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
    target: str | None = None,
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
    if target:
        out["target"] = target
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
    shown: list[dict] | None = None,
) -> dict:
    """组信封。

    ``issues`` 是**完整**问题集，`ok` / `summary.errors` 永远由它算 —— 过滤参数不能把门禁骗过去。
    ``shown`` 是过滤后要展示的子集（不给则等于 ``issues``）；`summary.shown` 记录展示了多少条。
    """
    issues = list(issues)
    displayed = list(issues if shown is None else shown)
    by_severity = severity_counts(issues)
    summary: dict = dict(counts or {})
    summary["issues"] = len(issues)
    summary["shown"] = len(displayed)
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
        envelope["issues"] = displayed
    if data is not None:
        envelope["data"] = data
    if changed is not None:
        envelope["changed"] = changed
    if artifacts is not None:
        envelope["artifacts"] = artifacts
    return envelope


def exit_code_for(envelope: dict) -> int:
    return EXIT_OK if envelope.get("ok") else EXIT_ISSUES


def emit(envelope: dict, out: "Path | None" = None) -> int:
    """把信封写到 stdout（需要时同时写 ``out`` 文件），返回对应退出码。

    ``out`` 由 ``--json-out`` 给出：工具自己以 UTF-8 + LF 写文件，
    绕开 Windows PowerShell 5.1 里 ``>`` 会把 stdout 变成 UTF-16 的坑。
    """
    enable_utf8_stdout()
    text = json.dumps(envelope, ensure_ascii=False, indent=2)
    if out is not None:
        path = Path(out)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text + "\n", encoding="utf-8", newline="\n")
        except OSError as exc:
            print(f"写入 --json-out 失败：{path}（{exc}）", file=sys.stderr)
            return EXIT_INTERNAL
    print(text)
    return exit_code_for(envelope)


# --------------------------------------------------------------------------- 参数约定


def parse_json_out(argv: list[str] | None = None) -> "Path | None":
    """解析 --json-out <path> / --json-out=<path>；没有则 None。"""
    args = list(sys.argv[1:] if argv is None else argv)
    for index, token in enumerate(args):
        if token == "--json-out":
            if index + 1 >= len(args):
                usage_error("--json-out 需要一个文件路径")
            return Path(args[index + 1])
        if token.startswith("--json-out="):
            value = token.split("=", 1)[1].strip()
            if not value:
                usage_error("--json-out 需要一个文件路径")
            return Path(value)
    return None


def parse_issue_filters(argv: list[str] | None = None) -> tuple[bool, set[str] | None]:
    """解析 --only-errors 与 --code=CODE1,CODE2，返回 (only_errors, codes)。"""
    args = list(sys.argv[1:] if argv is None else argv)
    only_errors = "--only-errors" in args
    codes: set[str] | None = None
    for token in args:
        if token == "--code":
            usage_error("--code 需要逗号分隔的列表，例如 --code=POWER_UNUSED,RELIC_RARITY_THIN")
        if token.startswith("--code="):
            raw = token.split("=", 1)[1]
            codes = {part.strip() for part in re.split(r"[,\s]+", raw) if part.strip()}
            if not codes:
                usage_error("--code 不能是空列表")
    if codes:
        unknown = sorted(codes - set(CODES))
        if unknown:
            usage_error(f"未登记的 code：{'、'.join(unknown)}（见 docs/tool-json.md 第 6 节）")
    return only_errors, codes


def filter_issues(
    issues: list[dict], only_errors: bool = False, codes: set[str] | None = None
) -> list[dict]:
    """按 --only-errors / --code 收窄展示集（不影响 ok 与 summary 的统计）。"""
    result = list(issues)
    if only_errors:
        result = [item for item in result if item["severity"] == "error"]
    if codes:
        result = [item for item in result if item["code"] in codes]
    return result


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
