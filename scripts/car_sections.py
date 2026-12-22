"""Araç gövdesi için enine kesit eğrileri (yarım araç, y >= 0) üretir: contours.json -> sections.json.

Her istasyonda (x) kesit, yandan üst profil H(x), üstten yarım genişlik W(x) ve alt profil B(x) ile ölçeklenen
parametrik bir şekildir. Blueprint'lerde olmayan bilgiler (omuz yüksekliği, bel çizgisi, tavan genişliği) PARAMS'ta
tahmindir; arka görünüşten okunan değerlere göre seçildi ve buradan ayarlanabilir.

Kesit noktaları (orta düzlemden aşağı doğru, her istasyonda 8 nokta; nokta sayısı sabit olduğu için loft düzgün):
  P0 (0, H)              orta düzlem üstü
  P1 (T/2, H - c1)       üst yüzey ortası (hafif bombe)
  P2 (T, H - drop)       kaput kenarı | A sütunu / tavan kenarı | bagaj kenarı
  P3                     çamurluk üstü | cam tabanı (bel çizgisinde, gövdeden içeride)
  PL                     bel çıkıntısı (camdan gövdeye geçen omuz rafı)
  P4 (W, zs)             omuz (en geniş)
  P5                     omuz altı içe kavis
  P6 (W - inset, B)      alt kenar
Bölgeler x'e göre (yan blueprint'ten okundu): kaput | ön cam (cowl → cam üstü) | tavan (→ roll bar) | arka eğim (→ bagaj)
| bagaj. Kaput/bagaj ile kabin arasındaki geçiş yumuşak bir harmanlamayla süreklidir.

Kullanım: python scripts/car_sections.py work/car [--stations 26]
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

PARAMS = {
    "shoulder_front": 520.0,     # ön çamurluk omuz (en geniş) yüksekliği (mm)
    "shoulder_rear": 650.0,      # arka çamurluk omuz yüksekliği (arka görünüş: tam genişlik ~650–700)
    "belt_front": [674.0, 860.0],    # bel çizgisi (x, z): yan blueprint'te ayna bu çizgiye oturuyor
    "belt_rear": [2600.0, 935.0],
    "cowl_x": 800.0,             # ön cam tabanı
    "windshield_top_x": 1500.0,  # ön cam üstü / tavan başlangıcı
    "hoop_x": 2150.0,            # roll bar (yumuşak tavanın arkası)
    "deck_x": 2900.0,            # arka eğimin bagaja indiği yer
    "a_pillar_base_half": 700.0, # A sütunu tabanı yarım genişliği (cowl)
    "roof_half_width": 590.0,    # tavan yarım genişliği (arka görünüş: tavan ~1100–1200 mm)
    "blend": 360.0,              # kaput/bagaj <-> kabin geçiş uzunluğu (mm)
    "hood_edge_drop": 40.0,      # kaput/bagaj kenarının ortadan düşüşü
    "pillar_edge_drop": 30.0,    # A sütunu kenarının düşüşü
    "roof_edge_drop": 70.0,      # tavan kenarının düşüşü
    "glass_inset": 200.0,        # cam tabanının gövde omzundan içeride kalışı
    "ledge_inset": 30.0,         # bel çıkıntısı köşesinin omuzdan içeride kalışı
    "ledge_drop": 25.0,          # bel çıkıntısının bel çizgisinden düşüşü
    "bottom_inset": 70.0,        # alt kenarın omuzdan içeride kalışı
}


def interp(pts, x):
    """Parça parça doğrusal enterpolasyon (x'e göre sıralı [x, v] listesi; dışarıda uç değer)."""
    if x <= pts[0][0]:
        return pts[0][1]
    for (xa, va), (xb, vb) in zip(pts, pts[1:]):
        if xa <= x <= xb:
            return va + (vb - va) * (x - xa) / (xb - xa) if xb > xa else va
    return pts[-1][1]


def lerp(a, b, t):
    return a + (b - a) * t


def smoothstep(e0, e1, x):
    t = min(1.0, max(0.0, (x - e0) / (e1 - e0)))
    return t * t * (3 - 2 * t)


def section(x, H, W, B, P, wheelbase):
    zs = lerp(P["shoulder_front"], P["shoulder_rear"], min(1.0, max(0.0, x / wheelbase)))
    (bx0, bz0), (bx1, bz1) = P["belt_front"], P["belt_rear"]
    belt = bz0 + (bz1 - bz0) * (x - bx0) / (bx1 - bx0)
    bl = P["blend"]
    # kabin ağırlığı: cowl'da 0→1, bagaja inerken 1→0
    g = smoothstep(P["cowl_x"] - bl / 2, P["cowl_x"] + bl / 2, x) * (1 - smoothstep(P["deck_x"] - bl, P["deck_x"], x))
    # kabinde üst kenar (A sütunu / tavan / arka eğim) yarım genişliği ve düşüşü
    cx, wx, hx, dx = P["cowl_x"], P["windshield_top_x"], P["hoop_x"], P["deck_x"]
    if x <= wx:
        t = smoothstep(cx, wx, x)
        Tc, dc = lerp(P["a_pillar_base_half"], P["roof_half_width"], t), lerp(P["pillar_edge_drop"], P["roof_edge_drop"], t)
    elif x <= hx:
        Tc, dc = P["roof_half_width"], P["roof_edge_drop"]
    else:
        t = smoothstep(hx, dx, x)
        Tc, dc = lerp(P["roof_half_width"], 0.8 * W, t), lerp(P["roof_edge_drop"], P["hood_edge_drop"], t)
    T = min(lerp(0.80 * W, Tc, g), W - 20.0)
    dh = lerp(P["hood_edge_drop"], dc, g)
    zs = max(B + 60.0, min(zs, H - dh - 90.0))
    p2 = (T, H - dh)
    # kaput/bagaj: yuvarlak çamurluk (P3, PL omuza doğru); kabin: cam tabanı belde, altında bel çıkıntısı
    p3_h = (0.985 * W, (zs + H - dh) / 2)
    pl_h = (0.995 * W, zs + 0.3 * (p3_h[1] - zs))
    p3_c = (max(T + 10.0, W - P["glass_inset"]), belt)
    pl_c = (W - P["ledge_inset"], belt - P["ledge_drop"])
    p3 = [lerp(p3_h[i], p3_c[i], g) for i in range(2)]
    pl = [lerp(pl_h[i], pl_c[i], g) for i in range(2)]
    # sıra koruması: z yukarıdan aşağı kesin azalan, y'ler makul
    p3[1] = min(p3[1], p2[1] - 25.0)
    pl[1] = max(min(pl[1], p3[1] - 15.0), zs + 20.0)
    p3[1] = max(p3[1], pl[1] + 15.0)
    p5 = (W - 25.0, zs - 0.55 * (zs - B))
    p6 = (max(W - P["bottom_inset"], 0.5 * W), B)
    pts2 = [(0.0, H), (T / 2, H - 0.03 * T), p2, tuple(p3), tuple(pl), (W, zs), p5, p6]
    return [[round(x, 2), round(y, 2), round(z, 2)] for y, z in pts2]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("--stations", type=int, default=32)
    ap.add_argument("--end_gap", type=float, default=15.0, help="Uç istasyonların araç ucundan uzaklığı (mm)")
    a = ap.parse_args()
    root = Path(a.folder)
    d = json.loads((root / "contours.json").read_text(encoding="utf-8"))
    c3 = d["curves3d"]
    Hc = [[p[0], p[2]] for p in c3["side_top"]]
    Wc = [[p[0], p[1]] for p in c3["plan_outline"]]
    Bc = sorted([[p[0], p[2]] for k in ("bottom_front", "bottom_sill", "bottom_rear") for p in c3.get(k, [])])
    x0, x1 = Hc[0][0] + a.end_gap, Hc[-1][0] - a.end_gap
    n = a.stations
    # uçlarda sık, ortada seyrek (kosinüs dağılımı): burun ve kuyruktaki hızlı şekil değişimi için
    xs = [x0 + (x1 - x0) * (1 - math.cos(math.pi * i / (n - 1))) / 2 for i in range(n)]
    secs = {f"sec_{i:02d}": section(x, interp(Hc, x), interp(Wc, x), interp(Bc, x), PARAMS, d["wheelbase"])
            for i, x in enumerate(xs)}
    out = {"params": PARAMS, "stations": [round(x, 1) for x in xs], "curves3d": dict(secs)}
    out["curves3d"]["guide_top"] = [s[0] for s in secs.values()]
    out["curves3d"]["guide_shoulder"] = [s[5] for s in secs.values()]
    out["curves3d"]["guide_bottom"] = [s[-1] for s in secs.values()]
    (root / "sections.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{n} kesit, x {xs[0]:.0f} … {xs[-1]:.0f} mm")
    for k in ("sec_00", f"sec_{n // 2:02d}", f"sec_{n - 1:02d}"):
        print(k, secs[k])


if __name__ == "__main__":
    main()
