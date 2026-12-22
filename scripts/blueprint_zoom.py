"""Blueprint'in bir bölgesini mm ızgarasıyla büyütür (karakter çizgilerini elle okumak için).

Kullanım: python scripts/blueprint_zoom.py work/car top 0 0 350 160 --scale 3 [--out zoom_top_a.png]
Görünüş 'side' ise ızgara x/z, 'top' ise x/y (y: orta çizgiden sola pozitif) mm etiketlidir.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from PIL import Image, ImageDraw


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("view", choices=["side", "top"])
    ap.add_argument("box", nargs=4, type=int, help="x0 y0 x1 y1 (piksel)")
    ap.add_argument("--scale", type=int, default=3)
    ap.add_argument("--grid", type=int, default=10, help="Izgara aralığı (piksel)")
    ap.add_argument("--out")
    a = ap.parse_args()
    root = Path(a.folder)
    d = json.loads((root / "contours.json").read_text(encoding="utf-8"))
    k = d["scale_mm_per_px"]
    fx = -d["measured"]["front_overhang"] / k  # ön aks pikseli göreli: x_mm = (px - fx_px) * k
    fx_px = -fx
    ground = 191 if a.view == "side" else None
    centre = d["measured"]["top_view_centre_px"]
    x0, y0, x1, y1 = a.box
    S = a.scale
    im = Image.open(root / "blueprints" / f"{a.view}.jpg").convert("RGB").crop((x0, y0, x1, y1))
    im = im.resize(((x1 - x0) * S, (y1 - y0) * S), Image.LANCZOS)
    dr = ImageDraw.Draw(im)
    for py in range((y0 // a.grid) * a.grid, y1, a.grid):
        if py < y0:
            continue
        Y = (py - y0) * S
        dr.line([(0, Y), (im.width, Y)], fill=(255, 150, 150), width=1)
        lab = f"z{round((ground - py) * k)}" if a.view == "side" else f"y{round((centre - py) * k)}"
        dr.text((2, Y + 1), lab, fill=(200, 0, 0))
    for px in range((x0 // (2 * a.grid)) * 2 * a.grid, x1, 2 * a.grid):
        if px < x0:
            continue
        X = (px - x0) * S
        dr.line([(X, 0), (X, im.height)], fill=(150, 150, 255), width=1)
        dr.text((X + 2, im.height - 12), f"x{round((px - fx_px) * k)}", fill=(0, 0, 200))
    out = root / (a.out or f"zoom_{a.view}_{x0}_{y0}.png")
    im.save(out)
    print(out)


if __name__ == "__main__":
    main()
