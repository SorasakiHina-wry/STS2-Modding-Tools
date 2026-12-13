"""工具脚本共用的依赖检查（缺依赖时给一句能看懂的提示，而不是让子脚本抛 traceback）。"""
from __future__ import annotations

import sys


def require_pillow(script: str) -> None:
    """确认当前解释器装了 Pillow；没有就带着「怎么修」退出。"""
    try:
        import PIL  # noqa: F401
    except ImportError:
        sys.exit(
            f"{script} 需要 Pillow，但当前解释器没有装：\n"
            f"  {sys.executable}\n"
            "修法二选一：\n"
            f"  1) 给它装：  \"{sys.executable}\" -m pip install pillow\n"
            "  2) 换解释器： 设置环境变量 STS2_PYTHON 指向带 Pillow 的 python\n"
        )
