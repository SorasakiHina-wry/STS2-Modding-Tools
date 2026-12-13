#!/usr/bin/env python3
"""Build resources/png/final-cards from cards/ + new-cards/.

Rules
- 同名素材优先用 new-cards/ 的版本；缺失则回退 cards/。
- 按既有发布规格居中裁切 + 缩放 + 256 色抖动：
    一般卡 500x380，先古卡 820x1146（先古按 cards/ 里的原图尺寸 1024x1536 识别）。
- 输出到 resources/png/final-cards/（打包脚本的卡图源）。

Usage:
    python tools/prepare_final_cards.py -c saria

日常维护请用 tools/assets_sync.py（统一资产清单，会按需调用本脚本）：
    python tools/assets_sync.py -c saria --apply
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _deps import require_pillow  # noqa: E402

require_pillow("prepare_final_cards.py")

from PIL import Image

from _charpaths import add_character_arg, paths  # noqa: E402

NORMAL_SIZE = (500, 380)
ANCIENT_SIZE = (820, 1146)


def target_size(name: str, old_root: Path) -> tuple[int, int]:
    """先古卡在 cards/ 里是竖版 1024x1536。"""
    src = old_root / f"{name}.png"
    if src.exists():
        with Image.open(src) as im:
            if im.height > im.width:
                return ANCIENT_SIZE
    return NORMAL_SIZE


def crop_to_ratio(im: Image.Image, size: tuple[int, int]) -> Image.Image:
    tw, th = size
    w, h = im.size
    ratio = tw / th
    if w / h > ratio:
        nw = round(h * ratio)
        x = (w - nw) // 2
        return im.crop((x, 0, x + nw, h))
    nh = round(w / ratio)
    y = (h - nh) // 2
    return im.crop((0, y, w, y + nh))


def main() -> int:
    parser = add_character_arg()
    args = parser.parse_args()
    p = paths(args.character)
    res = p.project.parents[1] / "resources" / "png"
    old_root = res / "cards"
    new_root = res / "new-cards"
    out_root = res / "final-cards"

    if not old_root.is_dir():
        raise SystemExit(f"找不到旧卡图目录：{old_root}")

    names = sorted(pp.stem for pp in old_root.glob("*.png"))
    out_root.mkdir(parents=True, exist_ok=True)

    from_new, from_old, missing = [], [], []
    for name in names:
        new_src = new_root / f"{name}.png"
        old_src = old_root / f"{name}.png"
        if new_src.exists():
            src, origin = new_src, "new"
            from_new.append(name)
        elif old_src.exists():
            src, origin = old_src, "old"
            from_old.append(name)
        else:
            missing.append(name)
            continue

        size = target_size(name, old_root)
        with Image.open(src) as im:
            im = im.convert("RGB")
            im = crop_to_ratio(im, size)
            im = im.resize(size, Image.LANCZOS)
            im = im.quantize(colors=256, method=Image.Quantize.FASTOCTREE)
            im.save(out_root / f"{name}.png", optimize=True)

    print(f"输出目录: {out_root}")
    print(f"共 {len(names)} 张：new-cards {len(from_new)}，cards {len(from_old)}，缺失 {len(missing)}")
    if from_old:
        print("回退旧图：")
        for n in from_old:
            print("  ", n)
    if missing:
        print("两边都缺：", missing)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
