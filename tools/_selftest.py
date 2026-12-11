#!/usr/bin/env python3
"""`--json` 契约自查 + 文档 code 表同步。

    python tools/_selftest.py                # 检查（工作区里所有带设计表的角色 × 所有 --json 入口）
    python tools/_selftest.py --sync-codes   # 重新生成 docs/tool-json.md 第 6 节的 code 表

检查项：
  * stdout 恰好是一个 JSON 对象，信封必填字段齐全且类型正确；
  * `ok` 与 `summary.errors`、退出码三者一致；
  * 每个 issue 的 `code` 都在 `tools/_jsonio.py` 的 CODES 里登记，`severity` 合法；
  * `sel` 形状正确，`path` 是工作区相对路径；
  * `--json=summary` 不带 `issues`，`--json=issues` 不带 `data`；
  * 缺 `-c` / 非法 `--json=` 取值时退出 2 且 stdout 为空；
  * 人读输出仍然存在且退出码是 0/1（不是回归成报错）；
  * docs/tool-json.md 的 code 表与 CODES 完全一致（不漂）。

不 golden 整个 `data`：设计表天天在变，锁形状和 code 集合就够了。
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _jsonio import CODES, EXIT_OK, SCHEMA, SEVERITIES  # noqa: E402

WORKSPACE = Path(__file__).resolve().parent.parent
TOOLS = Path(__file__).resolve().parent
DOC = WORKSPACE / "docs" / "tool-json.md"
TMP = WORKSPACE / ".tmp"

BEGIN = "<!-- codes:begin -->"
END = "<!-- codes:end -->"
CODES_BLOCK_RE = re.compile(re.escape(BEGIN) + r"(.*?)" + re.escape(END), re.S)
ABS_PATH_RE = re.compile(r"^(?:[A-Za-z]:[\\/]|/)")


# --------------------------------------------------------------------------- 外壳


class Checker:
    def __init__(self) -> None:
        self.failures: list[str] = []
        self.total = 0

    def check(self, ok: bool, label: str, detail: str = "") -> bool:
        self.total += 1
        if not ok:
            self.failures.append(f"{label}｜{detail}" if detail else label)
        return ok


def run_tool(*argv: str, drop_env: tuple[str, ...] = ()) -> tuple[int, str, str]:
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    for name in drop_env:
        env.pop(name, None)
    proc = subprocess.run(
        [sys.executable, *argv], cwd=str(WORKSPACE),
        capture_output=True, text=True, encoding="utf-8", env=env,
    )
    return proc.returncode, proc.stdout, proc.stderr


def discover_characters() -> list[str]:
    found: list[str] = []
    for child in sorted(WORKSPACE.iterdir()):
        if child.is_dir() and (child / "mods-src" / child.name / "design" / "cards.md").is_file():
            found.append(child.name)
    return found


# --------------------------------------------------------------------------- 信封校验


def check_issue(ck: Checker, label: str, index: int, item) -> None:
    where = f"{label} · issues[{index}]"
    if not ck.check(isinstance(item, dict), f"{where} 必须是对象", type(item).__name__):
        return
    code = item.get("code")
    ck.check(code in CODES, f"{where}.code 未登记", repr(code))
    ck.check(item.get("severity") in SEVERITIES,
             f"{where}.severity 非法", repr(item.get("severity")))
    message = item.get("message")
    ck.check(isinstance(message, str) and message.strip() != "",
             f"{where}.message 必须是非空字符串", repr(message)[:80])

    sheet, kind, entry = item.get("sheet"), item.get("kind"), item.get("entry")
    if "sel" in item:
        expected_sel = f"{sheet}#{kind}:{entry}"
        ck.check(item["sel"] == expected_sel, f"{where}.sel 与 sheet/kind/entry 不一致",
                 f"{item['sel']} != {expected_sel}")

    path = item.get("path")
    if path is not None:
        ck.check(isinstance(path, str) and not ABS_PATH_RE.match(path),
                 f"{where}.path 必须是工作区相对路径", repr(path))
        ck.check("\\" not in path, f"{where}.path 必须用正斜杠", repr(path))

    target = item.get("target")
    if target is not None:
        ck.check(isinstance(target, str) and not ABS_PATH_RE.match(target),
                 f"{where}.target 必须是相对路径", repr(target))
        ck.check("\\" not in target, f"{where}.target 必须用正斜杠", repr(target))

    line = item.get("line")
    if line is not None:
        ck.check(isinstance(line, int) and line > 0, f"{where}.line 必须是正整数", repr(line))


def check_envelope(
    ck: Checker, label: str, exit_code: int, stdout: str, stderr: str,
    *, character: str, mode: str, command: str,
) -> dict | None:
    if not ck.check(exit_code in (0, 1),
                    f"{label} 退出码只能是 0/1",
                    f"拿到 {exit_code}；stderr={stderr.strip()[:300]}"):
        return None

    try:
        envelope = json.loads(stdout)
    except Exception as exc:  # noqa: BLE001
        ck.check(False, f"{label} stdout 不是单个 JSON 对象",
                 f"{exc}；开头={stdout[:160]!r}；stderr={stderr.strip()[:160]}")
        return None

    if not ck.check(isinstance(envelope, dict), f"{label} 顶层必须是对象",
                    type(envelope).__name__):
        return None

    ck.check(envelope.get("schema") == SCHEMA, f"{label}.schema", repr(envelope.get("schema")))
    ck.check(envelope.get("character") == character, f"{label}.character 应为 {character}",
             repr(envelope.get("character")))
    ck.check(envelope.get("tool") in ("cardspec", "design_check", "build_pck", "assets_sync",
                                      "release_check", "tag_implemented"),
             f"{label}.tool 非法", repr(envelope.get("tool")))
    ck.check(envelope.get("command") == command, f"{label}.command 应为 {command}",
             repr(envelope.get("command")))

    summary = envelope.get("summary")
    if ck.check(isinstance(summary, dict), f"{label}.summary 必须是对象", type(summary).__name__):
        for key in ("issues", "shown", "errors", "warnings", "infos"):
            ck.check(isinstance(summary.get(key), int), f"{label}.summary.{key} 必须是整数",
                     repr(summary.get(key)))

    issues = envelope.get("issues")
    if mode == "summary":
        ck.check("issues" not in envelope, f"{label} summary 模式不应带 issues 字段")
    else:
        if ck.check(isinstance(issues, list), f"{label}.issues 必须是数组", type(issues).__name__):
            for index, item in enumerate(issues):
                check_issue(ck, label, index, item)
            if isinstance(summary, dict):
                ck.check(summary.get("shown") == len(issues),
                         f"{label}.summary.shown 与实际条数不符",
                         f"{summary.get('shown')} != {len(issues)}")
                ck.check(summary.get("issues", 0) >= len(issues),
                         f"{label}.summary.issues 不能小于展示条数",
                         f"{summary.get('issues')} < {len(issues)}")

    if mode in ("issues", "summary"):
        ck.check("data" not in envelope, f"{label} {mode} 模式不应带 data 字段")

    ok = envelope.get("ok")
    ck.check(isinstance(ok, bool), f"{label}.ok 必须是布尔", repr(ok))
    if isinstance(ok, bool) and isinstance(summary, dict):
        ck.check(ok == (summary.get("errors") == 0), f"{label}.ok 与 summary.errors 不一致",
                 f"ok={ok} errors={summary.get('errors')}")
        ck.check(exit_code == (0 if ok else 1), f"{label} 退出码与 ok 不一致",
                 f"exit={exit_code} ok={ok}")

    return envelope


def check_pending_data(ck: Checker, label: str, envelope: dict) -> None:
    data = envelope.get("data")
    if not ck.check(isinstance(data, dict), f"{label}.data 必须是对象", type(data).__name__):
        return
    for key in ("cards", "powers", "mechanics", "relics"):
        bucket = data.get(key)
        if not ck.check(isinstance(bucket, list), f"{label}.data.{key} 必须是数组",
                        type(bucket).__name__):
            continue
        for entry in bucket:
            if not ck.check(isinstance(entry, dict), f"{label}.data.{key}[] 必须是对象",
                            type(entry).__name__):
                continue
            ck.check("code_file" in entry, f"{label}.data.{key}[] 缺 code_file",
                     repr(entry.get("name")))
            ck.check("sheet" in entry, f"{label}.data.{key}[] 缺 sheet", repr(entry.get("name")))


def check_changed_data(ck: Checker, label: str, envelope: dict) -> None:
    data = envelope.get("data")
    if not ck.check(isinstance(data, dict), f"{label}.data 必须是对象", type(data).__name__):
        return
    ck.check(isinstance(data.get("in_git"), bool), f"{label}.data.in_git 必须是布尔",
             repr(data.get("in_git")))
    sheets = data.get("sheets")
    if ck.check(isinstance(sheets, dict), f"{label}.data.sheets 必须是对象", type(sheets).__name__):
        for name, entry in sheets.items():
            for key in ("added", "modified", "removed"):
                ck.check(isinstance(entry.get(key), list),
                         f"{label}.data.sheets[{name}].{key} 必须是数组",
                         type(entry.get(key)).__name__)


# --------------------------------------------------------------------------- 文档同步


def codes_table() -> str:
    lines = ["| code | 默认级别 | 说明 |", "|---|---|---|"]
    for code, (severity, description) in CODES.items():
        lines.append(f"| `{code}` | {severity} | {description} |")
    return "\n".join(lines)


def sync_codes() -> bool:
    text = DOC.read_text(encoding="utf-8")
    new = CODES_BLOCK_RE.sub(lambda _m: f"{BEGIN}\n{codes_table()}\n{END}", text, count=1)
    if new == text:
        return False
    # newline="\n"：.gitattributes 要求 LF，别让 Windows 的默认翻译改成 CRLF
    DOC.write_text(new, encoding="utf-8", newline="\n")
    return True


def check_doc(ck: Checker) -> None:
    if not ck.check(DOC.is_file(), "docs/tool-json.md 存在", str(DOC)):
        return
    text = DOC.read_text(encoding="utf-8")
    match = CODES_BLOCK_RE.search(text)
    if not ck.check(bool(match), "docs/tool-json.md 里有 codes:begin/codes:end 标记"):
        return
    block = match.group(1)
    in_doc = set(re.findall(r"`([A-Z][A-Z0-9_]{2,})`", block))
    missing = sorted(set(CODES) - in_doc)
    extra = sorted(in_doc - set(CODES))
    ck.check(not missing, "docs/tool-json.md 的 code 表缺登记项",
             f"{missing}（跑 --sync-codes）")
    ck.check(not extra, "docs/tool-json.md 里有未登记的 code", f"{extra}")


# --------------------------------------------------------------------------- main


def main(argv: list[str]) -> int:
    if "--sync-codes" in argv:
        changed = sync_codes()
        print("已更新 docs/tool-json.md 的 code 表" if changed else "code 表已是最新")
        return EXIT_OK

    ck = Checker()
    characters = discover_characters()
    if not ck.check(bool(characters), "没有发现任何角色",
                    "需要 <角色>/mods-src/<角色>/design/cards.md"):
        return 1
    print(f"角色：{'、'.join(characters)}\n")

    for character in characters:
        cardspec = str(TOOLS / "cardspec.py")
        design_check = str(TOOLS / "design_check.py")

        code, out, err = run_tool(cardspec, "-c", character, "--json=issues")
        check_envelope(ck, f"cardspec --json=issues [{character}]", code, out, err,
                       character=character, mode="issues", command="check")

        code, out, err = run_tool(cardspec, "-c", character, "--json=summary")
        check_envelope(ck, f"cardspec --json=summary [{character}]", code, out, err,
                       character=character, mode="summary", command="check")

        code, out, err = run_tool(cardspec, "-c", character, "--json")
        envelope = check_envelope(ck, f"cardspec --json [{character}]", code, out, err,
                                  character=character, mode="full", command="check")
        if envelope is not None:
            ck.check(isinstance(envelope.get("data"), dict), f"cardspec --json [{character}].data 必须存在")

        code, out, err = run_tool(cardspec, "-c", character, "--json", "--pending")
        envelope = check_envelope(ck, f"cardspec --json --pending [{character}]", code, out, err,
                                  character=character, mode="full", command="pending")
        if envelope is not None:
            check_pending_data(ck, f"cardspec --json --pending [{character}]", envelope)

        code, out, err = run_tool(cardspec, "-c", character, "--json", "--changed")
        envelope = check_envelope(ck, f"cardspec --json --changed [{character}]", code, out, err,
                                  character=character, mode="full", command="changed")
        if envelope is not None:
            check_changed_data(ck, f"cardspec --json --changed [{character}]", envelope)

        code, out, err = run_tool(design_check, "-c", character, "--json=issues")
        check_envelope(ck, f"design_check --json=issues [{character}]", code, out, err,
                       character=character, mode="issues", command="check")

        code, out, err = run_tool(design_check, "-c", character, "--json=summary")
        check_envelope(ck, f"design_check --json=summary [{character}]", code, out, err,
                       character=character, mode="summary", command="check")

        # 过滤器：只影响展示集，不能影响 ok / summary.issues
        code, out, err = run_tool(cardspec, "-c", character, "--json=issues", "--only-errors")
        envelope = check_envelope(ck, f"cardspec --only-errors [{character}]", code, out, err,
                                  character=character, mode="issues", command="check")
        if envelope is not None:
            leaked = [i["code"] for i in envelope["issues"] if i["severity"] != "error"]
            ck.check(not leaked, f"cardspec --only-errors [{character}] 混进了非 error", str(leaked[:5]))

        code, out, err = run_tool(cardspec, "-c", character, "--json=issues",
                                  "--code=RELIC_RARITY_THIN")
        envelope = check_envelope(ck, f"cardspec --code [{character}]", code, out, err,
                                  character=character, mode="issues", command="check")
        if envelope is not None:
            leaked = [i["code"] for i in envelope["issues"] if i["code"] != "RELIC_RARITY_THIN"]
            ck.check(not leaked, f"cardspec --code [{character}] 混进了别的 code", str(leaked[:5]))

        # --json-out：工具自己写 UTF-8 文件，内容与 stdout 一致
        out_path = TMP / f"_selftest-{character}.json"
        out_path.unlink(missing_ok=True)
        code, out, err = run_tool(cardspec, "-c", character, "--json=issues",
                                  "--json-out", str(out_path))
        ck.check(code in (0, 1), f"cardspec --json-out [{character}] 退出码", str(code))
        if ck.check(out_path.is_file(), f"cardspec --json-out [{character}] 没写文件", str(out_path)):
            raw = out_path.read_bytes()
            ck.check(not raw.startswith(b"\xff\xfe") and not raw.startswith(b"\xef\xbb\xbf"),
                     f"cardspec --json-out [{character}] 应是 UTF-8 无 BOM", raw[:3].hex())
            ck.check(json.loads(raw.decode("utf-8")) == json.loads(out),
                     f"cardspec --json-out [{character}] 内容与 stdout 不一致")
            out_path.unlink(missing_ok=True)

        # build_pck --check：缺产物时必须报 PCK_OUT_OF_DATE 且退出 1
        pck_out = TMP / f"_selftest-{character}.pck"
        pck_sidecar = pck_out.with_name(pck_out.name + ".inputs.json")
        pck_out.unlink(missing_ok=True)
        pck_sidecar.unlink(missing_ok=True)
        code, out, err = run_tool(str(TOOLS / "build_pck.py"), "-c", character,
                                  "--check", "--out", str(pck_out), "--json=issues")
        envelope = check_envelope(ck, f"build_pck --check [{character}]", code, out, err,
                                  character=character, mode="issues", command="check")
        if envelope is not None:
            ck.check(not envelope["ok"], f"build_pck --check [{character}] 缺产物时应 ok=false")
            ck.check(any(i["code"] == "PCK_OUT_OF_DATE" for i in envelope["issues"]),
                     f"build_pck --check [{character}] 应报 PCK_OUT_OF_DATE")

        # assets_sync：--source-only 必须完全不看部署层（打包门禁依赖这一点）
        assets_sync = str(TOOLS / "assets_sync.py")
        code, out, err = run_tool(assets_sync, "-c", character, "--json=issues")
        check_envelope(ck, f"assets_sync --json=issues [{character}]", code, out, err,
                       character=character, mode="issues", command="check")

        code, out, err = run_tool(assets_sync, "-c", character, "--source-only", "--json=issues")
        envelope = check_envelope(ck, f"assets_sync --source-only [{character}]", code, out, err,
                                  character=character, mode="issues", command="check")
        if envelope is not None:
            deploy_codes = [i["code"] for i in envelope["issues"]
                            if i["code"].startswith("ASSET_DEPLOY_")]
            ck.check(not deploy_codes,
                     f"assets_sync --source-only [{character}] 不应报部署层问题", str(deploy_codes[:5]))

        # 发版检查 + 标记工具：只验证信封契约（内容取决于角色当前状态）
        code, out, err = run_tool(str(TOOLS / "release_check.py"), "-c", character, "--json=issues")
        check_envelope(ck, f"release_check --json=issues [{character}]", code, out, err,
                       character=character, mode="issues", command="check")

        code, out, err = run_tool(str(TOOLS / "tag_implemented.py"), "-c", character,
                                  "--dry-run", "--json=issues")
        envelope = check_envelope(ck, f"tag_implemented --json=issues [{character}]", code, out, err,
                                  character=character, mode="issues", command="plan")
        if envelope is not None:
            ck.check(envelope["ok"], f"tag_implemented [{character}] 不应有 error")
            ck.check(envelope["summary"].get("updated", 0) == 0,
                     f"tag_implemented --dry-run [{character}] 不应改动任何条目")

        # 人读输出还在，且不是回归成报错
        code, out, err = run_tool(cardspec, "-c", character)
        ck.check(code in (0, 1), f"cardspec 人读 [{character}] 退出码", f"{code}；{err.strip()[:200]}")
        ck.check(out.strip() != "", f"cardspec 人读 [{character}] stdout 为空")

        code, out, err = run_tool(design_check, "-c", character)
        ck.check(code in (0, 1), f"design_check 人读 [{character}] 退出码", f"{code}；{err.strip()[:200]}")
        ck.check(out.strip() != "", f"design_check 人读 [{character}] stdout 为空")

    # 用法错误：缺 -c、非法 --json= 取值
    cardspec = str(TOOLS / "cardspec.py")
    code, out, err = run_tool(cardspec, "--json=issues", drop_env=("STS2_CHARACTER",))
    ck.check(code == 2 and out.strip() == "",
             "cardspec --json 缺 -c 应为用法错误", f"exit={code} stdout={out[:80]!r}")
    ck.check("STS2_CHARACTER" in err or "-c" in err, "缺 -c 的提示应点名怎么补", err.strip()[:200])

    code, out, err = run_tool(cardspec, "-c", characters[0], "--json=BOGUS")
    ck.check(code == 2 and out.strip() == "",
             "非法 --json= 取值应为用法错误", f"exit={code} stdout={out[:80]!r}")

    code, out, err = run_tool(cardspec, "-c", characters[0], "--json=issues", "--code=NOPE")
    ck.check(code == 2 and out.strip() == "",
             "未登记的 --code 应为用法错误", f"exit={code} stdout={out[:80]!r}")

    code, out, err = run_tool(cardspec, "-c", characters[0], "--json-out", str(TMP / "x.json"))
    ck.check(code == 2 and out.strip() == "",
             "--json-out 不带 --json 应为用法错误", f"exit={code} stdout={out[:80]!r}")

    code, out, err = run_tool(str(TOOLS / "assets_sync.py"), "-c", characters[0],
                              "--json", "--deploy")
    ck.check(code == 2 and out.strip() == "",
             "assets_sync --json 与 --deploy 同用应为用法错误", f"exit={code} stdout={out[:80]!r}")

    check_doc(ck)

    if ck.failures:
        print(f"[失败] {len(ck.failures)} / {ck.total} 项检查失败:\n")
        for failure in ck.failures:
            print(f"  - {failure}")
        return 1

    print(f"[通过] {ck.total} 项检查全部通过")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main(sys.argv))
