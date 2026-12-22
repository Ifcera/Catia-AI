"""Araç blueprint'lerinden (yan + üst görünüş) mm cinsinden siluet eğrileri çıkarır. Asistandaki blueprint_contours
aracıyla aynı işlem; mantık catia_aibot/blueprint.py extract_vehicle içinde.

Kullanım: python scripts/blueprint_car.py work/car [--wheelbase 2630]   (görseller: <klasör>/blueprints/side.jpg, top.jpg)
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from catia_aibot import blueprint as bp  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("--wheelbase", type=float, default=2630.0)
    ap.add_argument("--step", type=int, default=3, help="Çıktıdaki nokta aralığı (piksel)")
    ap.add_argument("--smooth", type=int, default=7, help="Kayan ortalama penceresi (nokta)")
    ap.add_argument("--tol", type=float, default=5.0, help="Seyreltme toleransı (mm)")
    a = ap.parse_args()
    root = Path(a.folder)
    res = bp.extract_vehicle(root / "blueprints" / "side.jpg", root / "blueprints" / "top.jpg", root,
                             wheelbase=a.wheelbase, step=a.step, window=a.smooth, tol=a.tol)
    print(json.dumps({k: res[k] for k in ("scale_mm_per_px", "measured", "wheels")}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
