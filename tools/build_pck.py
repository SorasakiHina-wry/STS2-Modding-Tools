#!/usr/bin/env python3
"""从 `assets/` 构建 `<角色>.pck`（纯 Python，不需要装 Godot）。

PCK 里只装 `assets/localization/*` 与 `assets/spine/*`；图片走散文件
（PCK 内的 `.ctex` 在 mod 环境加载不可靠，见 `docs/pitfalls.md` 第 5 条）。

实现直接复用 vendored 的纯 Python 构建器
`vendor/sts2-modding-mcp/sts2mcp/pck_builder.py`，按文件路径加载，不引 MCP 服务器。

产物与 sidecar：

    <工程>/build/<角色>.pck
    <工程>/build/<角色>.pck.inputs.json   # 输入内容哈希 + 产出 sha256

**是否重建看内容哈希，不看 mtime**（git checkout / 解压会改 mtime，会产生假阳性）。

用法：
    python tools/build_pck.py -c saria            # 输入变了才重建
    python tools/build_pck.py -c saria --force    # 无条件重建
    python tools/build_pck.py -c saria --check    # 只检查；需要重建时退出 1
    python tools/build_pck.py -c saria --json     # JSON 信封（见 docs/tool-json.md）
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _charpaths import add_character_arg, paths  # noqa: E402
from _jsonio import (  # noqa: E402
    EXIT_OK,
    JSON_MODES,
    build_envelope,
    emit,
    enable_utf8_stdout,
    issue,
    parse_json_out,
    rel,
    resolve_character,
    usage_error,
)

WORKSPACE = Path(__file__).resolve().parent.parent
BUILDER_PATH = (WORKSPACE / "vendor" / "sts2-modding-mcp" / "sts2mcp" / "pck_builder.py")

SIDECAR_SUFFIX = ".inputs.json"
SIDECAR_VERSION = 1


def load_builder():
    """按文件路径加载 vendored 的 build_pck，避免拉起整个 MCP 包。"""
    if not BUILDER_PATH.is_file():
        raise SystemExit(f"找不到 PCK 构建实现：{BUILDER_PATH}")
    spec = importlib.util.spec_from_file_location("_sts2_pck_builder", BUILDER_PATH)
    if spec is None or spec.loader is None:
        raise SystemExit(f"无法加载 PCK 构建实现：{BUILDER_PATH}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.build_pck


def hash_tree(root: Path) -> tuple[str, dict[str, str]]:
    """整棵输入目录的内容哈希（按相对路径排序后整体再哈希一次）。"""
    files: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.name.startswith("."):
            continue
        files[path.relative_to(root).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    digest = hashlib.sha256(
        json.dumps(files, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()
    return digest, files


def sidecar_for(pck: Path) -> Path:
    return pck.with_name(pck.name + SIDECAR_SUFFIX)


def read_sidecar(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write_sidecar(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8", newline="\n",
    )


def main(argv: list[str]) -> int:
    parser = add_character_arg(argparse.ArgumentParser(
        description="从 assets/ 构建 <角色>.pck（内容哈希驱动，不看 mtime）"))
    parser.add_argument("--source", metavar="DIR", default=None,
                        help="输入目录（默认 <工程>/assets）")
    parser.add_argument("--prefix", metavar="PREFIX", default=None,
                        help="PCK 内路径前缀（默认 <角色>/）")
    parser.add_argument("--out", metavar="PCK", default=None,
                        help="输出路径（默认 <工程>/build/<角色>.pck）")
    parser.add_argument("--force", action="store_true", help="无条件重建")
    parser.add_argument("--check", action="store_true", help="只检查是否需要重建")
    parser.add_argument("--json", nargs="?", const="full", default=None,
                        help="输出 JSON 信封：--json / --json=issues / --json=summary")
    parser.add_argument("--json-out", metavar="PATH", default=None,
                        help="同时把信封以 UTF-8 写入该文件")
    args = parser.parse_args(argv[1:])

    json_mode = args.json
    out_file = parse_json_out(argv)
    if json_mode is not None:
        if json_mode not in JSON_MODES:
            usage_error(f"--json 的值只能是 {'/'.join(JSON_MODES)}，收到「{json_mode}」")
        enable_utf8_stdout()
        args.character = resolve_character(argv)
    elif out_file is not None:
        usage_error("--json-out 只能和 --json 一起用")

    if args.check and args.force:
        usage_error("--check 与 --force 不能同时用")

    p = paths(args.character)
    source = Path(args.source) if args.source else p.project / "assets"
    prefix = args.prefix if args.prefix is not None else f"{args.character}/"
    pck = Path(args.out) if args.out else p.project / "build" / f"{args.character}.pck"
    sidecar = sidecar_for(pck)

    issues: list[dict] = []
    counts = {"source_files": 0, "pck_bytes": 0}

    def finish(command: str, data: dict | None, changed: list[dict] | None = None,
               human: str = "") -> int:
        if json_mode is None:
            if human:
                print(human)
            return EXIT_OK if not any(i["severity"] == "error" for i in issues) else 1
        # 与 cardspec 一致：issues / summary 模式不给 data，summary 模式也不给 issues
        keep_data = json_mode == "full"
        return emit(build_envelope(
            tool="build_pck", character=args.character, command=command,
            issues=issues,
            data=data if keep_data else None,
            changed=(changed if keep_data else None),
            counts=counts,
            include_issues=json_mode != "summary",
        ), out_file)

    if not source.is_dir():
        issues.append(issue(
            "ASSETS_NOT_FOUND", f"输入目录不存在：{source}", path=source,
            hint="确认角色名，或用 --source 指定目录"))
        return finish("check" if args.check else "build", None,
                      human=f"输入目录不存在：{source}")

    digest, files = hash_tree(source)
    counts["source_files"] = len(files)
    previous = read_sidecar(sidecar)
    previous_digest = previous.get("inputs_digest")
    pck_exists = pck.is_file()
    up_to_date = pck_exists and previous_digest == digest

    base_data = {
        "source": rel(source),
        "prefix": prefix,
        "pck": rel(pck),
        "sidecar": rel(sidecar),
        "pck_exists": pck_exists,
        "inputs": {"digest": digest, "files": len(files)},
        "previous_inputs_digest": previous_digest,
        "up_to_date": up_to_date,
    }

    if args.check:
        if up_to_date:
            return finish("check", dict(base_data, rebuilt=False),
                          human=f"PCK 是最新的：{rel(pck)}")
        reason = "PCK 不存在" if not pck_exists else "输入已变化"
        issues.append(issue(
            "PCK_OUT_OF_DATE",
            f"{rel(pck)} 需要重建（{reason}）",
            path=pck, field="pck",
            expected=digest, actual=previous_digest,
            hint="跑 python tools/build_pck.py -c <角色>"))
        return finish("check", dict(base_data, rebuilt=False),
                      human=f"需要重建（{reason}）：{rel(pck)}")

    changed: list[dict] = []
    rebuilt = False
    if up_to_date and not args.force:
        message = f"无需重建（输入未变）：{rel(pck)}"
    else:
        build_pck = load_builder()
        pck.parent.mkdir(parents=True, exist_ok=True)
        result = build_pck(str(source), str(pck), base_prefix=prefix, convert_pngs=True)
        if not result.get("success"):
            issues.append(issue(
                "PCK_BUILD_FAILED",
                f"构建 {rel(pck)} 失败：{result.get('error')}",
                path=source, actual=result.get("error")))
            return finish("build", dict(base_data, rebuilt=False),
                          human=f"构建失败：{result.get('error')}")
        rebuilt = True
        sha = hashlib.sha256(pck.read_bytes()).hexdigest()
        write_sidecar(sidecar, {
            "version": SIDECAR_VERSION,
            "tool": "build_pck",
            "character": args.character,
            "source": rel(source),
            "prefix": prefix,
            "output": rel(pck),
            "inputs_digest": digest,
            "inputs_count": len(files),
            "files": files,
            "pck_sha256": sha,
            "pck_bytes": pck.stat().st_size,
            "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        })
        changed = [{"file": rel(pck), "kind": "pck"},
                   {"file": rel(sidecar), "kind": "sidecar"}]
        message = f"已重建：{rel(pck)}（{pck.stat().st_size} 字节，sha256 {sha[:16]}）"

    sha = hashlib.sha256(pck.read_bytes()).hexdigest() if pck.is_file() else None
    counts["pck_bytes"] = pck.stat().st_size if pck.is_file() else 0
    data = dict(base_data, rebuilt=rebuilt, pck_sha256=sha, pck_exists=pck.is_file())
    return finish("build", data, changed or None, human=message)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
