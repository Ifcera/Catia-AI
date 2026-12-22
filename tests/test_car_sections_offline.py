"""Araç kesit modeli (scripts/car_sections.py) — CATIA gerekmez."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from car_sections import PARAMS, section  # noqa: E402


def test_sections_are_ordered_in_every_region():
    # kaput, ön cam, tavan, arka eğim, bagaj ve uçlar
    for x, H, W in ((-889, 595, 190), (-200, 830, 965), (900, 950, 960), (1500, 1230, 965), (2400, 1210, 995),
                    (3000, 990, 990), (3618, 734, 340)):
        pts = section(x, H, W, 105.0, PARAMS, 2630.0)
        assert len(pts) == 8
        zs = [p[2] for p in pts]
        assert all(a > b for a, b in zip(zs, zs[1:])), (x, zs)      # orta üstten aşağı kesin azalan
        assert all(0 <= p[1] <= W + 1e-6 for p in pts), (x, pts)     # yarım araç, genişliği aşmaz


def test_cabin_has_glass_tumblehome_and_ledge():
    pts = section(1700, 1250, 965, 105.0, PARAMS, 2630.0)
    roof_edge, glass_base, ledge, shoulder = pts[2], pts[3], pts[4], pts[5]
    assert roof_edge[1] == PARAMS["roof_half_width"]
    assert roof_edge[1] < glass_base[1] < ledge[1] < shoulder[1]    # cam içe yatık, altında bel çıkıntısı
    assert abs(glass_base[2] - 900) < 30                             # cam tabanı bel çizgisinde
