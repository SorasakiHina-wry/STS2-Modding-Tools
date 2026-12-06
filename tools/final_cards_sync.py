#!/usr/bin/env python3
"""维护 resources/png/final-cards 的来源记录（new-cards / cards）。

背景
- `final-cards/` 是打包用的压缩卡图，由 `cards/` + `new-cards/` 合成；
  `new-cards/` 里有同名图时优先用它，否则回退 `cards/`。
- `cards/` 与 `new-cards/` 都不入库（版权素材），所以**来源信息只能靠清单**记录。

清单
- 位置：`resources/png/final-cards/manifest.json`（会进 git，但不会被打包）。
- 每张卡记录：来源目录、源文件 sha256、输出文件 sha256、输出尺寸。
- 有了它就能回答：「这张卡现在是新图还是旧图」「我后来往 new-cards 补的图，哪些还没进 final-cards」。

用法
    python tools/final_cards_sync.py -c saria            # 检查（默认），有漂移时退出码 1
    python tools/final_cards_sync.py -c saria --apply    # 重建有变化/缺失的卡图并更新清单
    python tools/final_cards_sync.py -c saria --report   # 列出仍在用 cards/ 旧图的卡
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _charpaths import add_character_arg, paths  # noqa: E402
from prepare_final_cards import crop_to_ratio, target_size  # noqa: E402

MANIFEST_VERSION = 1


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def render(src: Path, dst: Path, size: tuple[int, int]) -> None:
    with Image.open(src) as im:
        im = im.convert("RGB")
        im = crop_to_ratio(im, size)
        im = im.resize(size, Image.LANCZOS)
        im = im.quantize(colors=256, method=Image.Quantize.FASTOCTREE)
        im.save(dst, optimize=True)


def expected(name: str, old_root: Path, new_root: Path) -> dict:
    new_src = new_root / f"{name}.png"
    old_src = old_root / f"{name}.png"
    if new_src.exists():
        src, source = new_src, "new-cards"
    elif old_src.exists():
        src, source = old_src, "cards"
    else:
        raise FileNotFoundError(name)
    return {
        "source": source,
        "source_sha256": sha256(src),
        "size": list(target_size(name, old_root)),
    }


def load_manifest(manifest_path: Path) -> dict:
    if not manifest_path.exists():
        return {"version": MANIFEST_VERSION, "cards": {}}
    return json.loads(manifest_path.read_text(encoding="utf-8"))


def scan(p) -> tuple[Path, Path, Path, Path]:
    res = p.project.parents[1] / "resources" / "png"
    return res / "cards", res / "new-cards", res / "final-cards", res / "final-cards" / "manifest.json"


def main() -> int:
    parser = add_character_arg()
    parser.add_argument("--apply", action="store_true", help="重建有变化的卡图并更新清单")
    parser.add_argument("--report", action="store_true", help="列出仍在用 cards/ 旧图的卡")
    args = parser.parse_args()

    p = paths(args.character)
    old_root, new_root, out_root, manifest_path = scan(p)
    if not old_root.is_dir():
        raise SystemExit(f"找不到卡图目录：{old_root}")

    names = sorted(pp.stem for pp in old_root.glob("*.png"))
    manifest = load_manifest(manifest_path)
    recorded: dict = manifest.get("cards", {})

    pending: list[tuple[str, str]] = []   # (name, reason)
    outputs: dict[str, dict] = {}
    changed_any = False

    for name in names:
        try:
            exp = expected(name, old_root, new_root)
        except FileNotFoundError:
            pending.append((name, "两边都没有源图"))
            continue

        out = out_root / f"{name}.png"
        rec = recorded.get(name)
        exp_output_sha = rec.get("output_sha256") if rec else None

        if args.apply:
            need_render = (
                rec is None
                or rec.get("source") != exp["source"]
                or rec.get("source_sha256") != exp["source_sha256"]
                or not out.exists()
                or sha256(out) != exp_output_sha
            )
            if need_render:
                out_root.mkdir(parents=True, exist_ok=True)
                render(new_root / f"{name}.png" if exp["source"] == "new-cards" else old_root / f"{name}.png",
                       out, tuple(exp["size"]))
                changed_any = True
                reason = "新增" if rec is None else (
                    f"来源 {rec.get('source')} -> {exp['source']}" if rec.get("source") != exp["source"]
                    else "源图或输出有变化"
                )
                pending.append((name, reason))
            outputs[name] = {
                "source": exp["source"],
                "source_sha256": exp["source_sha256"],
                "output_sha256": sha256(out),
                "size": exp["size"],
            }
        else:
            if rec is None:
                pending.append((name, "清单里没有记录"))
            else:
                if rec.get("source") != exp["source"]:
                    pending.append((name, f"来源变了：{rec.get('source')} -> {exp['source']}"))
                elif rec.get("source_sha256") != exp["source_sha256"]:
                    pending.append((name, "源图内容变了"))
                if not out.exists():
                    pending.append((name, "缺输出文件"))
                elif sha256(out) != rec.get("output_sha256"):
                    pending.append((name, "输出文件被改动（需 --apply 重建）"))

    # 清单里有、cards/ 里已经没有的条目
    stale = sorted(set(recorded) - set(names))
    if stale:
        if args.apply:
            for name in stale:
                recorded.pop(name, None)
            changed_any = True
            for name in stale:
                pending.append((name, "源图已删除，清单条目移除"))
        else:
            for name in stale:
                pending.append((name, "清单条目已过时"))

    if args.report:
        from_cards = [n for n in names if recorded.get(n, {}).get("source") == "cards"]
        from_new = [n for n in names if recorded.get(n, {}).get("source") == "new-cards"]
        unknown = [n for n in names if n not in recorded]
        print(f"final-cards 共 {len(names)} 张：new-cards {len(from_new)}，cards {len(from_cards)}，未记录 {len(unknown)}")
        if from_cards:
            print("仍在用 cards/ 旧图：")
            for n in from_cards:
                print("  ", n)
        if unknown:
            print("未记录（先跑 --apply）：")
            for n in unknown:
                print("  ", n)
        return 0

    if args.apply:
        manifest = {
            "version": MANIFEST_VERSION,
            "rule": "同名的 new-cards 优先，缺失时回退 cards；输出为 500x380（先古 820x1146）压缩图",
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "cards": dict(sorted(outputs.items())),
        }
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        counts = {"new-cards": 0, "cards": 0}
        for item in outputs.values():
            counts[item["source"]] += 1
        print(f"清单已更新：{manifest_path}")
        print(f"共 {len(outputs)} 张：new-cards {counts['new-cards']}，cards {counts['cards']}")
        if pending:
            print(f"本次处理 {len(pending)} 张：")
            for name, reason in pending:
                print(f"  {name}: {reason}")
        else:
            print("没有需要重建的卡图。")
        return 0

    if pending:
        print(f"发现 {len(pending)} 处漂移（跑 --apply 修复）：")
        for name, reason in pending:
            print(f"  {name}: {reason}")
        return 1

    print(f"清单与源图/输出一致（{len(names)} 张）。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
