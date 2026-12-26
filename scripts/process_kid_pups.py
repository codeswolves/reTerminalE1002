"""把生成的汪汪队小狗白底头像抠成透明 WEBP，供小猫打卡页内嵌使用。

用法: python scripts/process_kid_pups.py
"""

import glob
import os
from collections import deque

import numpy as np
from PIL import Image, ImageFilter

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_DIR = os.path.join(BASE_DIR, "assets", "kid_pups")
OUT_DIR = os.path.join(BASE_DIR, "assets", "kid_pups", "ready")
SIZE = 160
MASK_SCALE = 512


def _flood_background(rgb):
    """从四边泛洪找出与边缘相连的白底区域，避免误删白色毛色。"""
    h, w, _ = rgb.shape
    mn = rgb.min(axis=2).astype(np.int16)
    mx = rgb.max(axis=2).astype(np.int16)
    whiteish = (mn >= 236) & ((mx - mn) <= 22)

    bg = np.zeros((h, w), dtype=bool)
    q = deque()
    for x in range(w):
        for y in (0, h - 1):
            if whiteish[y, x] and not bg[y, x]:
                bg[y, x] = True
                q.append((y, x))
    for y in range(h):
        for x in (0, w - 1):
            if whiteish[y, x] and not bg[y, x]:
                bg[y, x] = True
                q.append((y, x))
    while q:
        y, x = q.popleft()
        for ny, nx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
            if 0 <= ny < h and 0 <= nx < w and whiteish[ny, nx] and not bg[ny, nx]:
                bg[ny, nx] = True
                q.append((ny, nx))
    return bg, mn


def _dilate(mask, steps=2):
    out = mask.copy()
    for _ in range(steps):
        d = out.copy()
        d[1:, :] |= out[:-1, :]
        d[:-1, :] |= out[1:, :]
        d[:, 1:] |= out[:, :-1]
        d[:, :-1] |= out[:, 1:]
        out = d
    return out


def cutout(path, out_path):
    im = Image.open(path).convert("RGB")
    small = im.resize((MASK_SCALE, MASK_SCALE), Image.Resampling.LANCZOS)
    rgb = np.asarray(small)
    bg, mn = _flood_background(rgb)
    edge = _dilate(bg, steps=2) & ~bg

    alpha = np.full((MASK_SCALE, MASK_SCALE), 255, dtype=np.float32)
    # 白底与浅色描边按亮度渐变，保留柔和边缘
    alpha[bg] = 0
    alpha[edge] = np.clip((246 - mn[edge]) / 18.0, 0, 1) * 255

    alpha_img = Image.fromarray(alpha.astype(np.uint8), "L").filter(ImageFilter.GaussianBlur(0.6))
    rgba = small.convert("RGBA")
    rgba.putalpha(alpha_img)

    box = alpha_img.point(lambda v: 255 if v > 24 else 0).getbbox()
    if box:
        left, top, right, bottom = box
        side = max(right - left, bottom - top)
        cx, cy = (left + right) // 2, (top + bottom) // 2
        half = side // 2 + 4
        square = (max(0, cx - half), max(0, cy - half),
                  min(MASK_SCALE, cx + half), min(MASK_SCALE, cy + half))
        # 保证正方形裁剪
        x0, y0, x1, y1 = square
        s = max(x1 - x0, y1 - y0)
        x0 = max(0, min(x0, MASK_SCALE - s))
        y0 = max(0, min(y0, MASK_SCALE - s))
        rgba = rgba.crop((x0, y0, min(MASK_SCALE, x0 + s), min(MASK_SCALE, y0 + s)))

    rgba = rgba.resize((SIZE, SIZE), Image.Resampling.LANCZOS)
    rgba.save(out_path, "WEBP", quality=88, method=6)
    return os.path.getsize(out_path)


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    files = sorted(glob.glob(os.path.join(SRC_DIR, "pup-*.png")))
    files += sorted(glob.glob(os.path.join(SRC_DIR, "princess-*.png")))
    for path in files:
        name = os.path.splitext(os.path.basename(path))[0] + ".webp"
        out = os.path.join(OUT_DIR, name)
        size = cutout(path, out)
        print(f"{name}: {size // 1024} KB")


if __name__ == "__main__":
    main()
