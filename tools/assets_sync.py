#!/usr/bin/env python3
"""统一资产清单：检测 resources/ 里所有「需要重新导入游戏」的素材。

背景
- 这个仓库的 `resources/` 是美术/音频/骨骼的**源目录**，打包时按固定规则复制/派生到
  `mods/<角色>/images|audio|spine`，很多素材还要先经过派生脚本（卡图压缩、头像缩放、
  遗物剪影、特效重命名）。
- 源目录整体不入库（版权素材），只有少数派生产物入库，所以「哪些素材改过、哪些还没
  导入游戏」必须靠一份哈希清单来记。

清单
- `resources/assets_manifest.json`（入库、不打包）：记录 `resources/` 下所有文件
  的 sha256，以及上次运行时的生成时间。
- 派生规则写在 `DERIVERS`：输入目录 → 输出目录 → 派生脚本。输入有变化时，
  `--apply` 会先跑对应脚本，再重写清单。
- 部署规则写在 `deploy_map()`：源文件 → 游戏目录 `mods/<角色>/` 下的目标文件。

用法
    python tools/assets_sync.py -c saria             # 检查（默认）：源/派生/已部署三层的漂移
    python tools/assets_sync.py -c saria --apply     # 重跑需要更新的派生脚本 + 重写清单
    python tools/assets_sync.py -c saria --deploy    # 把有变化的素材复制到游戏目录
    python tools/assets_sync.py -c saria --report    # 按类别汇总，不报错

游戏目录默认 `D:\\SteamLibrary\\steamapps\\common\\Slay the Spire 2`，可用
`--game-dir` 或环境变量 `STS2_GAME_DIR` 覆盖。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _charpaths import add_character_arg, paths  # noqa: E402
from _jsonio import (  # noqa: E402
    JSON_MODES,
    build_envelope,
    emit,
    enable_utf8_stdout,
    issue,
    parse_json_out,
    resolve_character,
    usage_error,
)

WORKSPACE = Path(__file__).resolve().parent.parent
DEFAULT_GAME_DIR = Path(os.environ.get(
    "STS2_GAME_DIR", r"D:\SteamLibrary\steamapps\common\Slay the Spire 2"))

MANIFEST_VERSION = 1
# 这些目录不是运行时素材：设计稿、参考图、清单自身
IGNORED_DIRS = {"psd", "reference"}

# 每个 issue code 的处置建议（不是重复解释，而是「跑哪条命令」）
HINTS = {
    "ASSET_SOURCE_NEW": "跑 assets_sync.py -c <角色> --apply 重写清单",
    "ASSET_SOURCE_CHANGED": "跑 assets_sync.py -c <角色> --apply 重写清单",
    "ASSET_SOURCE_REMOVED": "跑 assets_sync.py -c <角色> --apply 重写清单",
    "ASSET_DERIVED_STALE": "跑 assets_sync.py -c <角色> --apply 重建派生图",
    "ASSET_DEPLOY_MISSING": "跑 assets_sync.py -c <角色> --deploy",
    "ASSET_DEPLOY_STALE": "跑 assets_sync.py -c <角色> --deploy",
    "ASSET_DEPLOY_EXTRA": "确认后跑 assets_sync.py -c <角色> --prune 清理",
}

# 输入目录/文件 → 输出目录 → 派生脚本（输入有任何变化就重跑）
DERIVERS = [
    {
        "name": "final-cards",
        "inputs": ["png/cards", "png/new-cards"],
        "outputs": "png/final-cards",
        "script": "prepare_final_cards.py",
    },
    {
        "name": "icons",
        "inputs": ["png/sundry"],
        "outputs": "png/derived",
        "script": "prepare_icons.py",
    },
    {
        "name": "relic-outlines",
        "inputs": ["png/relics/derived/cropped"],
        "outputs": "png/relics/derived/outline",
        "script": "prepare_relic_outlines.py",
    },
    {
        "name": "vfx",
        "inputs": ["png/vfx"],
        "outputs": "png/derived/vfx",
        "script": "prepare_vfx.py",
    },
]

ICON_FILES = ["character_icon", "char_select", "char_select_bg", "map_marker"]


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def manifest_path(p) -> Path:
    return p.resources / "assets_manifest.json"


def resource_files(p) -> dict[str, str]:
    """resources/ 下所有文件 → sha256（跳过设计稿/参考图/清单）。"""
    result: dict[str, str] = {}
    root = p.resources
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root)
        # 点文件不是素材：.gitkeep 之类的占位符会混进清单、还会误触发派生脚本
        if rel.name.startswith("."):
            continue
        if rel.name == "assets_manifest.json":
            continue
        if rel.parts and rel.parts[0] in IGNORED_DIRS:
            continue
        result[rel.as_posix()] = sha256(path)
    return result


def load_manifest(p) -> dict:
    mp = manifest_path(p)
    if not mp.exists():
        return {"version": MANIFEST_VERSION, "files": {}}
    return json.loads(mp.read_text(encoding="utf-8"))


def under(files: dict[str, str], rel_dir: str) -> dict[str, str]:
    prefix = rel_dir.rstrip("/") + "/"
    return {k: v for k, v in files.items() if k.startswith(prefix)}


def dirty_rules(p, old: dict[str, str], cur: dict[str, str]) -> list[dict]:
    """哪些派生规则的输入有变化（新增/修改/删除）。

    输入目录现在是空的（例如骨架仓库只放了 `.gitkeep` 占位）就不算 dirty：
    没有可派生的东西，硬跑 `prepare_icons.py` 之类只会失败。
    """
    dirty = []
    for rule in DERIVERS:
        changed = 0
        current_files = 0
        for rel_dir in rule["inputs"]:
            o = under(old, rel_dir)
            c = under(cur, rel_dir)
            changed += len(set(o.items()) ^ set(c.items()))  # 任一 hash 或集合差异
            current_files += len(c)
        if changed and current_files:
            dirty.append({**rule, "changed": changed})
    return dirty


def run_deriver(p, script: str) -> int:
    """跑派生脚本；缺 Pillow 时直接给出可执行的修法，而不是让子进程抛 traceback。"""
    from _deps import require_pillow
    require_pillow(script)
    cmd = [sys.executable, str(WORKSPACE / "tools" / script), "-c", p.character]
    print("  $", " ".join(cmd))
    return subprocess.call(cmd)


def deploy_map(p, game_root: Path) -> dict[Path, Path]:
    """游戏目录文件 → 源文件（与 package.ps1 的复制规则保持一致）。

    返回以**目标**为键的映射：同一目标有多个来源时，后写入的覆盖前面的
    （例如 derived 里的角色图覆盖 sundry 原图，和打包顺序一致）。
    """
    char = p.character
    targets: dict[Path, Path] = {}
    images = game_root / "mods" / char / "images"

    def put(src: Path, dst: Path) -> None:
        targets[dst] = src

    # 卡图：final-cards → images/portraits
    card_renames = {"ProbeArmpng.png": "ProbeArm.png", "ProbeInsightpng.png": "ProbeInsight.png"}
    for src in (p.png / "final-cards").glob("*.png"):
        name = card_renames.get(src.name, src.name)
        put(src, images / "portraits" / name)

    # 状态图标 / 能量球 / 手部 / 特效
    for src in (p.png / "powers").glob("*.png"):
        put(src, images / "powers" / src.name)
    for src in (p.png / "orb").glob("*.png"):
        put(src, images / "orb" / src.name)
    for src in (p.png / "hand").glob("*.png"):
        put(src, images / "hand" / src.name)
    for src in (p.png / "derived" / "vfx").glob("*.png"):
        put(src, images / "vfx" / src.name)

    # 角色图标：先 sundry 原图，再 derived（后者覆盖，和打包顺序一致）
    wanted = {f"{n}_{char}" for n in ICON_FILES}
    for src in (p.png / "sundry").glob("*.png"):
        if src.stem in wanted:
            put(src, images / src.name)
    for src in (p.png / "derived").glob("*.png"):
        if src.stem in wanted:
            put(src, images / src.name)

    # 转场遮罩
    transition = p.png / "sundry" / f"{char}_transition.png"
    if transition.exists():
        put(transition, images / "transition" / transition.name)

    # 遗物：大图 / 裁切 / 剪影
    relics = p.png / "relics" / "derived"
    for src in relics.glob("*.png"):
        put(src, images / "relics" / src.name)
    for src in (relics / "cropped").glob("*.png"):
        put(src, images / "relics" / "cropped" / src.name)
    for src in (relics / "outline").glob("*.png"):
        put(src, images / "relics" / "outline" / src.name)

    # 音效
    for src in (p.resources / "ogg").glob("*.ogg"):
        put(src, game_root / "mods" / char / "audio" / src.name)

    # Spine：只认打包脚本用到的两个目录（fight/4.2 与 4.2），平铺到 spine/
    for spine_dir in (p.resources / "spine" / "fight" / "4.2", p.resources / "spine" / "4.2"):
        if not spine_dir.exists():
            continue
        for skel in spine_dir.glob("*.skel"):
            for ext in (".atlas", ".png", ".skel"):
                sibling = skel.with_suffix(ext)
                if sibling.exists():
                    put(sibling, game_root / "mods" / char / "spine" / sibling.name)
    return targets


def card_sources(p) -> dict[str, str]:
    """每张卡当前用的是 new-cards 还是 cards（供 final-cards 追溯）。"""
    cards_dir = p.png / "cards"
    new_dir = p.png / "new-cards"
    sources = {}
    for src in sorted(cards_dir.glob("*.png")):
        sources[src.stem] = "new-cards" if (new_dir / src.name).exists() else "cards"
    return sources


def find_extras(game_dir: Path, char: str, mapping: dict[Path, Path]) -> list[Path]:
    """游戏目录里有、但映射表里没有来源的文件（孤立文件）。"""
    mod = game_dir / "mods" / char
    mapped = set(mapping)
    extras: list[Path] = []
    for sub, pattern in (("images", "*.png"), ("audio", "*.ogg"), ("spine", "*")):
        root = mod / sub
        if not root.exists():
            continue
        for f in root.rglob(pattern):
            if f.is_file() and f not in mapped:
                extras.append(f)
    return sorted(extras)


def collect_check(p, game_dir: Path | None, source_only: bool = False) -> tuple[list[dict], int]:
    """收集漂移，返回 (分组, resources 文件数)。

    每个分组 = {code, header（人读标题）, items:[{text（人读行尾）, message, path}]}。
    人读输出与 JSON 都从这一份渲染，两边不会漂。
    """
    old = load_manifest(p).get("files", {})
    cur = resource_files(p)
    groups: list[dict] = []

    def add_group(code: str, header: str, items: list[dict]) -> None:
        if items:
            groups.append({"code": code, "header": header, "items": items})

    new = sorted(set(cur) - set(old))
    gone = sorted(set(old) - set(cur))
    changed = sorted(k for k in set(cur) & set(old) if cur[k] != old[k])

    def file_item(rel: str, marker: str, message_prefix: str) -> dict:
        return {"text": f"{marker} {rel}", "message": f"{message_prefix}：{rel}", "path": p.resources / rel}

    add_group("ASSET_SOURCE_NEW", f"新增 {len(new)} 个文件：",
              [file_item(k, "+", "源目录新增文件") for k in new])
    add_group("ASSET_SOURCE_CHANGED", f"修改 {len(changed)} 个文件：",
              [file_item(k, "~", "源文件已变更") for k in changed])
    add_group("ASSET_SOURCE_REMOVED", f"删除 {len(gone)} 个文件：",
              [file_item(k, "-", "源文件已删除") for k in gone])

    dirty = dirty_rules(p, old, cur)
    add_group("ASSET_DERIVED_STALE", "派生图需要重建：", [
        {"text": f"{rule['name']}: 输入有 {rule['changed']} 处差异（run --apply）",
         "message": f"派生图需要重建：{rule['name']}（输入有 {rule['changed']} 处差异）"}
        for rule in dirty
    ])

    if not source_only and game_dir is not None and game_dir.exists():
        mapping = deploy_map(p, game_dir)
        missing, stale = [], []
        for dst, src in mapping.items():
            if not dst.exists():
                missing.append((src, dst))
            elif sha256(dst) != sha256(src):
                stale.append((src, dst))
        extra = find_extras(game_dir, p.character, mapping)

        def target_item(pair, marker: str, message_prefix: str) -> dict:
            src, dst = pair
            rel_path = dst.relative_to(game_dir)
            # text 保持 Windows 原生分隔符（人读输出与改造前逐字一致）；
            # path 指向工作区里的源文件，target 是游戏目录内的相对路径
            return {"text": f"{marker} {rel_path}", "message": f"{message_prefix}：{rel_path.as_posix()}",
                    "path": src, "target": rel_path.as_posix()}

        add_group("ASSET_DEPLOY_MISSING", f"游戏目录缺少 {len(missing)} 个文件：",
                  [target_item(pair, "?", "游戏目录缺少文件") for pair in missing])
        add_group("ASSET_DEPLOY_STALE", f"游戏目录有 {len(stale)} 个文件过期：",
                  [target_item(pair, "!", "游戏目录文件过期") for pair in stale])
        add_group("ASSET_DEPLOY_EXTRA", f"游戏目录有 {len(extra)} 个无来源文件：",
                  [{"text": f"x {d.relative_to(game_dir)}",
                    "message": f"游戏目录有无来源文件：{d.relative_to(game_dir).as_posix()}",
                    "target": d.relative_to(game_dir).as_posix()} for d in sorted(extra)])

    return groups, len(cur)


def issues_from(groups: list[dict]) -> list[dict]:
    issues: list[dict] = []
    for group in groups:
        for item in group["items"]:
            issues.append(issue(
                group["code"], item["message"],
                path=item.get("path"),
                target=item.get("target"),
                hint=HINTS.get(group["code"]),
            ))
    return issues


def render_check(groups: list[dict], total_files: int, source_only: bool) -> list[str]:
    """人读输出（与改造前逐字一致：先标题行，再逐项）。"""
    if not groups:
        if source_only:
            return [f"资产清单与 resources/ 一致（{total_files} 个文件）。"]
        return [f"资产清单与 resources/、游戏目录一致（{total_files} 个文件）。"]
    lines = [f"发现 {sum(1 + len(g['items']) for g in groups)} 条："]
    for group in groups:
        lines.append(group["header"])
        lines.extend(f"  {item['text']}" for item in group["items"])
    return lines


def check(p, game_dir: Path | None, source_only: bool = False) -> int:
    groups, total = collect_check(p, game_dir, source_only)
    for line in render_check(groups, total, source_only):
        print(line)
    return 1 if groups else 0


def apply(p) -> int:
    old = load_manifest(p).get("files", {})
    cur = resource_files(p)
    dirty = dirty_rules(p, old, cur)
    if dirty:
        print("重建派生图：")
        for rule in dirty:
            print(f"- {rule['name']}（{rule['changed']} 处输入差异）")
            rc = run_deriver(p, rule["script"])
            if rc != 0:
                print(f"  派生脚本失败（exit {rc}）")
                return rc
    else:
        print("派生图没有需要重建的。")

    cur = resource_files(p)
    manifest = {
        "version": MANIFEST_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "cards_sources": card_sources(p),
        "files": dict(sorted(cur.items())),
    }
    manifest_path(p).write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"清单已更新：{manifest_path(p)}（{len(cur)} 个文件）")
    return 0


def deploy(p, game_dir: Path) -> int:
    if not game_dir.exists():
        print(f"游戏目录不存在：{game_dir}")
        return 1
    mapping = deploy_map(p, game_dir)
    copied = 0
    for dst, src in mapping.items():
        if dst.exists() and sha256(dst) == sha256(src):
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(src.read_bytes())
        copied += 1
        print(f"  {src.relative_to(p.resources)} -> {dst.relative_to(game_dir)}")
    print(f"已部署 {copied} 个文件到 {game_dir / 'mods' / p.character}")
    return 0


def prune(p, game_dir: Path) -> int:
    """删除游戏目录里没有来源的孤立文件（images / audio / spine）。"""
    if not game_dir.exists():
        print(f"游戏目录不存在：{game_dir}")
        return 1
    mapping = deploy_map(p, game_dir)
    extras = find_extras(game_dir, p.character, mapping)
    if not extras:
        print("没有孤立文件。")
        return 0
    for f in extras:
        print(f"  - {f.relative_to(game_dir)}")
        f.unlink()
    print(f"已删除 {len(extras)} 个孤立文件。")
    return 0


def report(p) -> int:
    old = load_manifest(p).get("files", {})
    cur = resource_files(p)
    print(f"resources/ 共 {len(cur)} 个文件；清单记录 {len(old)} 个")
    groups: dict[str, int] = {}
    for rel in cur:
        key = "/".join(rel.split("/")[:2]) if "/" in rel else rel
        groups[key] = groups.get(key, 0) + 1
    for key in sorted(groups):
        print(f"  {key}: {groups[key]}")
    cards = [k for k in cur if k.startswith("png/final-cards/")]
    print(f"  final-cards: {len(cards)} 张")
    sources = card_sources(p)
    if sources:
        new_count = sum(1 for v in sources.values() if v == "new-cards")
        old_names = [n for n, v in sources.items() if v == "cards"]
        print(f"  卡图来源: new-cards {new_count} 张，cards {len(old_names)} 张")
        if old_names:
            print("  仍在用 cards 旧图: " + ", ".join(old_names))
    return 0


def main() -> int:
    parser = add_character_arg()
    parser.add_argument("--apply", action="store_true", help="重跑需要更新的派生脚本并重写清单")
    parser.add_argument("--deploy", action="store_true", help="把有变化的素材复制到游戏目录")
    parser.add_argument("--prune", action="store_true", help="删除游戏目录里没有来源的孤立文件")
    parser.add_argument("--report", action="store_true", help="只汇总，不检查")
    parser.add_argument("--game-dir", type=Path, default=DEFAULT_GAME_DIR)
    parser.add_argument("--source-only", action="store_true",
                        help="检查只到「源→派生」为止，不检查游戏目录（打包门禁用）")
    parser.add_argument("--json", nargs="?", const="full", default=None,
                        help="输出 JSON 信封（只支持检查模式）：--json / --json=issues / --json=summary")
    parser.add_argument("--json-out", metavar="PATH", default=None,
                        help="同时把信封以 UTF-8 写入该文件")
    args = parser.parse_args()

    json_out = parse_json_out()
    json_mode = args.json
    if json_mode is not None:
        if json_mode not in JSON_MODES:
            usage_error(f"--json 的值只能是 {'/'.join(JSON_MODES)}，收到「{json_mode}」")
        if args.apply or args.deploy or args.prune or args.report:
            usage_error("--json 只用于检查模式；--apply / --deploy / --prune / --report 请用人读输出")
        enable_utf8_stdout()
        args.character = resolve_character(sys.argv)
    elif json_out is not None:
        usage_error("--json-out 只能和 --json 一起用")

    p = paths(args.character)
    if not p.resources.exists():
        if json_mode is not None:
            return emit(build_envelope(
                tool="assets_sync", character=args.character, command="check",
                issues=[issue("ASSETS_NOT_FOUND", f"没有 resources 目录：{p.resources}",
                              path=p.resources)],
                counts={"files": 0}), json_out)
        print(f"没有 resources 目录：{p.resources}")
        return 1

    if args.apply:
        rc = apply(p)
        if rc != 0:
            return rc
    if args.report:
        return report(p)
    if args.deploy:
        # 派生图过期时先别拷：否则会先把旧图同步进游戏目录，再在收尾检查里报「部署失败」
        stale_groups, _n = collect_check(p, None, source_only=True)
        stale_groups = [g for g in stale_groups if g["code"] == "ASSET_DERIVED_STALE"]
        if stale_groups:
            print("派生图过期，先重建再部署：")
            for group in stale_groups:
                print(group["header"])
                for item in group["items"]:
                    print(f"  {item['text']}")
            print(f"\n先跑：python tools/assets_sync.py -c {p.character} --apply")
            return 1
        rc = deploy(p, args.game_dir)
        if rc != 0:
            return rc
    if args.prune:
        rc = prune(p, args.game_dir)
        if rc != 0:
            return rc

    game_dir = None if args.source_only else (args.game_dir if args.game_dir.exists() else None)
    groups, total = collect_check(p, game_dir, args.source_only)
    issues = issues_from(groups)

    if json_mode is not None:
        return emit(build_envelope(
            tool="assets_sync", character=args.character, command="check",
            issues=issues,
            counts={"files": total, "source_only": args.source_only},
            include_issues=json_mode != "summary",
        ), json_out)

    for line in render_check(groups, total, args.source_only):
        print(line)
    return 1 if groups else 0


if __name__ == "__main__":
    sys.exit(main())
