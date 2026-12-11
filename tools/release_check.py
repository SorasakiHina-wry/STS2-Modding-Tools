#!/usr/bin/env python3
"""发版前一致性检查（只报告，不改任何文件）。

解决的是「版本号/标签/包名/PCK 全都对不上，但每一项单看都正常」这类静默漂移。
2026-12-11 实际踩过：`package.ps1` 打出了 16 天前的旧 PCK，而版本号、tag、zip 名全都一致。

硬性项（error，挡发版）：
  1. `mod_manifest.json` 的 version == `--expect`（没给就用 manifest 自己的版本）
  2. git tag `v<version>` 存在且指向 HEAD
  3. 工作区干净（`mods-src/<角色>/build/` 下的构建产物不算）
  4. `dist/<角色>-<version>.zip` 存在
  5. zip 内 `<角色>/<角色>.pck` 的 sha256 == `build/<角色>.pck`
  6. zip 内 `mod_manifest.json` 的 version == manifest 的 version
  7. `build/<角色>.pck` 的输入哈希 == 现在 `assets/` 的哈希（sidecar）
  8. `cardspec` 待办为空：`待实装` / `待修改` / `待删除`

警告（不挡发版）：
  - 未写状态标记的条目数
  - 未推送到远端
  - 工坊工作区 `dist/workshop/<角色>/content/` 里的产物比 `build/` 旧

用法：
    python tools/release_check.py -c saria
    python tools/release_check.py -c saria --expect v0.12.3
    python tools/release_check.py -c saria --json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_pck  # noqa: E402
import cardspec as cs  # noqa: E402
from _charpaths import add_character_arg, paths  # noqa: E402
from _jsonio import (  # noqa: E402
    EXIT_OK,
    JSON_MODES,
    build_envelope,
    emit,
    enable_utf8_stdout,
    filter_issues,
    issue,
    parse_issue_filters,
    parse_json_out,
    rel,
    resolve_character,
    usage_error,
)

PENDING_TAGS = ("待实装", "待修改", "待删除")
BUILD_EXEMPT = "mods-src/{character}/build/"


def git(repo: Path, *args: str) -> tuple[int, str]:
    proc = subprocess.run(["git", *args], cwd=str(repo), capture_output=True,
                          text=True, encoding="utf-8", errors="replace")
    return proc.returncode, proc.stdout.strip()


def sha256_of(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def zip_entries(zip_path: Path) -> dict[str, str]:
    """zip 内路径 -> 归一后的键（PS 5.1 的 Compress-Archive 用反斜杠分隔）。"""
    with zipfile.ZipFile(zip_path) as archive:
        return {name.replace("\\", "/"): name for name in archive.namelist()}


def zip_member_sha256(zip_path: Path, member: str) -> str | None:
    with zipfile.ZipFile(zip_path) as archive:
        try:
            with archive.open(member) as handle:
                return hashlib.sha256(handle.read()).hexdigest()
        except KeyError:
            return None


def zip_member_json(zip_path: Path, member: str) -> dict:
    with zipfile.ZipFile(zip_path) as archive:
        try:
            return json.loads(archive.read(member).decode("utf-8-sig"))
        except (KeyError, ValueError):
            return {}


def collect_pending(p) -> tuple[int, int]:
    """返回 (待办条目数, 未标记条目数)。"""
    pending = 0
    unmarked = 0
    groups = (
        (p.design / "cards.md", cs.parse_cards),
        (p.design / "powers.md", cs.parse_powers),
        (p.design / "mechanics.md", cs.parse_mechanics),
        (p.design / "relics.md", cs.parse_relics),
    )
    for path, parser in groups:
        for item in parser(path):
            if item.get("disabled"):
                continue
            name = str(item.get("name", "")).strip()
            if not name:
                continue
            status = str(item.get("status", "")).strip()
            if status in PENDING_TAGS:
                pending += 1
            elif not status:
                unmarked += 1
    return pending, unmarked


def run_checks(p, expect: str | None) -> tuple[list[dict], dict]:
    issues: list[dict] = []
    data: dict = {"character": p.character}

    manifest_path = p.project / "mod_manifest.json"
    manifest = {}
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
        except ValueError:
            manifest = {}
    version = str(manifest.get("version", "")).strip()
    data["manifest_version"] = version or None
    data["mod_id"] = manifest.get("id")

    # 1. 版本号
    target = (expect or version).lstrip("vV")
    data["expect"] = target or None
    if not version:
        issues.append(issue("RELEASE_MANIFEST_MISSING",
                            f"读不到 {rel(manifest_path)} 的 version",
                            path=manifest_path))
    elif target and version != target:
        issues.append(issue("RELEASE_VERSION_MISMATCH",
                            f"版本号不一致：manifest={version}，期望={target}",
                            path=manifest_path, field="version",
                            expected=target, actual=version,
                            hint="改 mod_manifest.json，或去掉 --expect"))

    # 2. git tag 指向 HEAD
    repo = p.mod_root
    code, head = git(repo, "rev-parse", "HEAD")
    if code != 0:
        issues.append(issue("RELEASE_GIT_UNAVAILABLE", f"{rel(repo)} 不是 git 仓库或读不到 HEAD",
                            path=repo))
        head = ""
    data["head"] = head or None

    tag = f"v{version}" if version else ""
    if version:
        code, tagged = git(repo, "rev-parse", "--verify", f"{tag}^{{commit}}")
        if code != 0:
            issues.append(issue("RELEASE_TAG_MISSING", f"找不到 git tag {tag}",
                                path=repo, expected=tag,
                                hint=f"git tag -a {tag} -m \"{tag}\""))
        elif head and tagged != head:
            issues.append(issue("RELEASE_TAG_NOT_HEAD",
                                f"tag {tag} 指向 {tagged[:8]}，HEAD 是 {head[:8]}",
                                path=repo, expected=head[:8], actual=tagged[:8]))

    # 3. 工作区干净（build 产物不算）
    exempt = BUILD_EXEMPT.format(character=p.character)
    code, status_text = git(repo, "status", "--porcelain")
    dirty = []
    build_dirty = []
    for line in status_text.splitlines():
        line = line.rstrip()
        if not line:
            continue
        path_part = line[3:].strip().strip('"').replace("\\", "/")
        if path_part.startswith(exempt) or (path_part.startswith("mods-src/") and "/build/" in path_part):
            build_dirty.append(path_part)
        else:
            dirty.append(path_part)
    data["dirty_files"] = dirty
    data["build_artifact_files"] = build_dirty
    if dirty:
        issues.append(issue("RELEASE_WORKTREE_DIRTY",
                            f"工作区有 {len(dirty)} 个未提交改动（本批任务没收尾？）",
                            path=repo, actual=dirty[:10],
                            hint="先提交；发版必须基于干净的 HEAD"))

    # 4-6. dist zip
    zip_path = p.dist / f"{p.character}-{version}.zip" if version else None
    data["zip"] = rel(zip_path) if zip_path else None
    if zip_path is not None and not zip_path.is_file():
        issues.append(issue("RELEASE_ZIP_MISSING", f"找不到发行包：{rel(zip_path)}",
                            path=zip_path, expected=f"{p.character}-{version}.zip",
                            hint=f"powershell -File tools\\package.ps1 -Character {p.character}"))
        zip_path = None

    pck = p.project / "build" / f"{p.character}.pck"
    pck_sha = sha256_of(pck)
    data["pck"] = rel(pck)
    data["pck_sha256"] = pck_sha

    if zip_path is not None:
        entries = zip_entries(zip_path)
        pck_member = f"{p.character}/{p.character}.pck"
        if pck_sha and pck_member not in entries:
            issues.append(issue("RELEASE_ZIP_PCK_MISSING",
                                f"zip 里没有 {pck_member}", path=zip_path, expected=pck_member))
        elif pck_sha:
            inner = zip_member_sha256(zip_path, entries[pck_member])
            if inner != pck_sha:
                issues.append(issue(
                    "RELEASE_ZIP_PCK_MISMATCH",
                    f"zip 内的 PCK 与 {rel(pck)} 不一致（zip={(inner or '')[:16]}，build={pck_sha[:16]}）",
                    path=zip_path, expected=pck_sha, actual=inner,
                    hint="重新跑 package.ps1（这次会先重建 PCK 再打包）"))

        manifest_member = f"{p.character}/mod_manifest.json"
        if manifest_member in entries:
            inner_manifest = zip_member_json(zip_path, entries[manifest_member])
            inner_version = str(inner_manifest.get("version", "")).strip()
            if version and inner_version != version:
                issues.append(issue(
                    "RELEASE_ZIP_MANIFEST_MISMATCH",
                    f"zip 内 manifest 的 version 是「{inner_version}」，与 {version} 不一致",
                    path=zip_path, field="version", expected=version, actual=inner_version))
        else:
            issues.append(issue("RELEASE_ZIP_MANIFEST_MISSING",
                                f"zip 里没有 {manifest_member}", path=zip_path,
                                expected=manifest_member))

    # 7. PCK 的输入哈希 == 现在的 assets/
    assets = p.project / "assets"
    sidecar = build_pck.sidecar_for(pck)
    if assets.is_dir() and pck.is_file():
        if not sidecar.is_file():
            issues.append(issue("RELEASE_PCK_STALE",
                                f"{rel(pck)} 没有构建记录（{rel(sidecar)}），无法确认与 assets/ 一致",
                                path=pck, hint="跑 python tools\\build_pck.py -c "
                                               f"{p.character} --force"))
        else:
            recorded = build_pck.read_sidecar(sidecar).get("inputs_digest")
            current, _files = build_pck.hash_tree(assets)
            data["pck_inputs_digest"] = current
            if recorded != current:
                issues.append(issue(
                    "RELEASE_PCK_STALE",
                    f"{rel(pck)} 的输入已变化（assets/ 改过但没重建 PCK）",
                    path=pck, expected=current, actual=recorded,
                    hint=f"跑 python tools\\build_pck.py -c {p.character}"))
    elif not pck.is_file():
        issues.append(issue("RELEASE_PCK_MISSING", f"找不到 {rel(pck)}",
                            path=pck, hint=f"跑 python tools\\build_pck.py -c {p.character}"))

    # 8. 待办为空（未标记只警告 —— 新角色搭表阶段会有大量未标记）
    pending, unmarked = collect_pending(p)
    data["pending_entries"] = pending
    data["unmarked_entries"] = unmarked
    if pending:
        issues.append(issue("RELEASE_PENDING_ENTRIES",
                            f"设计表里还有 {pending} 条待办（待实装/待修改/待删除）",
                            path=p.design, actual=pending, expected=0,
                            hint="跑 cardspec.py --pending 看是哪些；做完再跑 tag_implemented.py"))
    if unmarked:
        issues.append(issue("RELEASE_UNMARKED_ENTRIES",
                            f"有 {unmarked} 条没写状态标记（不挡发版，但建议补）",
                            path=p.design, actual=unmarked))

    # 警告：推送状态
    code, upstream = git(repo, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
    if code != 0 or not upstream:
        issues.append(issue("RELEASE_NOT_PUSHED", "没有配置上游分支，无法确认是否已推送",
                            path=repo, severity="info"))
    else:
        code, ahead = git(repo, "rev-list", "--count", f"@{u}..HEAD")
        if code == 0 and ahead not in ("", "0"):
            issues.append(issue("RELEASE_NOT_PUSHED", f"本地比 {upstream} 多 {ahead} 个提交",
                                path=repo, actual=int(ahead), severity="info"))

    # 警告：工坊工作区比 build/ 旧
    workshop = p.dist_workshop
    ws_pck = workshop / "content" / f"{p.character}.pck"
    data["workshop"] = rel(workshop)
    if ws_pck.is_file() and pck_sha:
        ws_sha = sha256_of(ws_pck)
        if ws_sha != pck_sha:
            issues.append(issue("RELEASE_WORKSHOP_STALE",
                                f"工坊工作区里的 PCK 与 {rel(pck)} 不一致",
                                path=ws_pck, expected=pck_sha, actual=ws_sha,
                                hint=f"跑 python tools\\sync_workshop.py -c {p.character}"))
    elif not workshop.is_dir():
        issues.append(issue("RELEASE_WORKSHOP_MISSING",
                            f"没有工坊工作区：{rel(workshop)}", severity="info"))

    return issues, data


def main(argv: list[str]) -> int:
    parser = add_character_arg(argparse.ArgumentParser(
        description="发版前一致性检查（只报告，不改任何文件）"))
    parser.add_argument("--expect", metavar="vX.Y.Z", default=None,
                        help="期望的版本号（默认用 mod_manifest.json 里的）")
    parser.add_argument("--json", nargs="?", const="full", default=None,
                        help="输出 JSON 信封：--json / --json=issues / --json=summary")
    parser.add_argument("--json-out", metavar="PATH", default=None,
                        help="同时把信封以 UTF-8 写入该文件")
    parser.add_argument("--only-errors", action="store_true", help="只展示 error 级 issue")
    parser.add_argument("--code", metavar="CODES", default=None, help="只展示指定 code")
    args = parser.parse_args(argv[1:])

    json_mode = args.json
    out_file = parse_json_out(argv)
    only_errors, codes = parse_issue_filters(argv)
    if json_mode is not None:
        if json_mode not in JSON_MODES:
            usage_error(f"--json 的值只能是 {'/'.join(JSON_MODES)}，收到「{json_mode}」")
        enable_utf8_stdout()
        args.character = resolve_character(argv)
    elif out_file is not None or only_errors or codes:
        usage_error("--json-out / --only-errors / --code 只能和 --json 一起用")

    p = paths(args.character)
    if not p.project.is_dir():
        return _fail(args, json_mode, out_file, p,
                     f"找不到角色工程目录：{p.project}")

    issues, data = run_checks(p, args.expect)
    errors = [item for item in issues if item["severity"] == "error"]

    if json_mode is not None:
        shown = filter_issues(issues, only_errors=only_errors, codes=codes)
        return emit(build_envelope(
            tool="release_check", character=args.character, command="check",
            issues=issues, shown=shown, data=data if json_mode == "full" else None,
            counts={"errors": len(errors)},
            include_issues=json_mode != "summary",
        ), out_file)

    print(f"发版检查：{args.character} v{data.get('manifest_version') or '?'}")
    if issues:
        print(f"\n检查到 {len(issues)} 项（{len(errors)} 项错误）：")
        for item in issues:
            flag = "错误" if item["severity"] == "error" else "提示"
            print(f"  [{flag}] {item['message']}")
            if item.get("hint"):
                print(f"         → {item['hint']}")
    if errors:
        print(f"\n不通过（{len(errors)} 项错误）。")
        return 1
    print("\n通过：版本号 / 标签 / 工作区 / 发行包 / PCK / 待办 都一致。")
    return EXIT_OK


def _fail(args, json_mode, out_file, p, message: str) -> int:
    if json_mode is not None:
        return emit(build_envelope(
            tool="release_check", character=args.character, command="check",
            issues=[issue("SHEETS_NOT_FOUND", message, path=p.project)],
            counts={},
        ), out_file)
    print(message, file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
