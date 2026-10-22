#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从 icons/logo-source.png 生成 macOS 应用图标集（icons/AppIcon.iconset）。
按 macOS Big Sur+ 原生规格：内容占画布 80.5%，圆角半径 ≈ 内容边长 22.37%。"""
import os
import sys

from PIL import Image, ImageDraw

BASE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(BASE, "logo-source.png")
OUT = os.path.join(BASE, "AppIcon.iconset")

SPECS = [
    (16, "icon_16x16.png"), (32, "icon_16x16@2x.png"),
    (32, "icon_32x32.png"), (64, "icon_32x32@2x.png"),
    (128, "icon_128x128.png"), (256, "icon_128x128@2x.png"),
    (256, "icon_256x256.png"), (512, "icon_256x256@2x.png"),
    (512, "icon_512x512.png"), (1024, "icon_512x512@2x.png"),
]


def build(img, size):
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    content = max(1, int(round(size * 0.805)))
    art = img.resize((content, content), Image.LANCZOS)
    s = content * 4                             # 掩码超采样，圆角平滑
    mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        [0, 0, s - 1, s - 1], radius=int(s * 0.2237), fill=255)
    mask = mask.resize((content, content), Image.LANCZOS)
    art.putalpha(mask)
    off = (size - content) // 2
    canvas.paste(art, (off, off), art)
    return canvas


def main():
    img = Image.open(SRC).convert("RGBA")
    side = min(img.size)                        # 居中方形裁剪
    img = img.crop(((img.width - side) // 2, (img.height - side) // 2,
                    (img.width + side) // 2, (img.height + side) // 2))
    os.makedirs(OUT, exist_ok=True)
    for size, name in SPECS:
        build(img, size).save(os.path.join(OUT, name))
    print("iconset 生成完成：", OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
