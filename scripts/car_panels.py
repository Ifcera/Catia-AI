"""Araç gövdesi — panel tabanlı modelleme verisi: karakter çizgileri ve panel kesitleri (contours.json -> panels.json).

Yaklaşım (GSD'de klasik iş akışı): her panel kendi karakterine uygun AYRI bir yüzey olarak, gerekenden büyük kurulur;
sonra blueprint'ten okunan plan çizgilerinin Z boyunca uzatılmış "duvarlarıyla" tam şekline kesilir. Paneller arası
geçişler yerine göre keskin (omuz kırılımı) ya da yumuşak (blend) olur.

Çizgiler blueprint'lerden mm ızgarasıyla elle okundu (scripts/blueprint_zoom.py):
- Üst görünüş: kaput kenarı (clamshell ayrım çizgisi), kaput kıvrım çizgisi, ön cam tabanı (cowl, planda öne kavisli).
- Yan görünüş: bel çizgisi, kapı kesim çizgileri, marşpiyel, davlumbaz tepeleri, far/stop/menfez konumları.

Kullanım: python scripts/car_panels.py work/car
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

# ---- üst görünüşten okunan plan çizgileri (x, y) mm; y orta çizgiden yana
HOOD_EDGE_PLAN = [(-780, 520), (-641, 620), (-510, 660), (-378, 690), (-115, 720), (148, 735), (411, 745), (674, 740),
                  (780, 715)]
HOOD_CREASE_PLAN = [(-770, 245), (-378, 280), (16, 300), (411, 330)]
COWL_PLAN = [(740, 0), (760, 300), (800, 550), (850, 700)]

# A sütunu (cam yan kenarı) planda: tabanda cowl köşesinden tavan köşesine; cam üst çerçevesi (header) planda
A_PILLAR_PLAN = [(850, 700), (1060, 665), (1280, 628), (1480, 590)]
HEADER_PLAN = [(1510, 0), (1502, 300), (1480, 590)]

# yumuşak tavan yan kenarı planda (üst görünüşte tavan açık çizilmiş; arka bağlantı tonneau kapağı kenarından okundu)
ROOF_EDGE_PLAN = [(1480, 660), (2120, 610), (2500, 650), (2900, 650)]  # önde A sütununun dış kenarından başlar
ROOF_REAR_X = 2900.0
SIDE_GLASS_REAR_X = 2120.0     # yan camın arka kenarı (roll bar)

# bagaj kapağı kenarı planda (üst görünüşte tonneau/bagaj kapağı kenarından): tavan arkasından kuyruğa
DECK_EDGE_PLAN = [(2900, 650), (3150, 650), (3400, 600), (3560, 450)]

# ---- yan görünüşten okunan çizgiler (x, z) mm
BELT_SIDE = [(674, 860), (1331, 920), (2120, 935), (2900, 950), (3172, 900), (3300, 860), (3435, 800), (3567, 740)]
DOOR_CUT_X = (860.0, 2135.0)
SKIRT_Z = 150.0

HOOD = {
    "x_from": -900.0, "x_to": 920.0, "stations": 14,
    "half_width": 830.0,       # kaput yüzeyi kaput kenarından (≈745) geniş kurulur, sonra kesilir
    "edge_drop": 45.0,         # kaput kenarında ortadan düşüş (bombe)
}


def interp(pts, x):
    pts = sorted(pts)
    if x <= pts[0][0]:
        return pts[0][1]
    for (xa, va), (xb, vb) in zip(pts, pts[1:]):
        if xa <= x <= xb:
            return va + (vb - va) * (x - xa) / (xb - xa) if xb > xa else va
    return pts[-1][1]


def extend(pts, before, after):
    """Açık bir plan çizgisini uçlarından teğet yönünde uzatır (kesici duvarın yüzeyi tamamen kesmesi için)."""
    (x0, y0), (x1, y1) = pts[0], pts[1]
    (xa, ya), (xb, yb) = pts[-2], pts[-1]

    def unit(dx, dy):
        n = (dx * dx + dy * dy) ** 0.5
        return dx / n, dy / n

    u0, u1 = unit(x0 - x1, y0 - y1), unit(xb - xa, yb - ya)
    return ([(x0 + u0[0] * before, y0 + u0[1] * before)] + list(pts) + [(xb + u1[0] * after, yb + u1[1] * after)])


FENDER = {
    "x_from": -760.0, "x_to": 900.0, "stations": 16,
    "muscle": 25.0, "muscle_x": 0.0, "muscle_len": 550.0,  # teker üstündeki kabarma (mm), merkezi ve yayılımı
    "to_door_from": 450.0,     # bu x'ten kapıya kadar kırılım çizgisi kapı profiline yaklaşır
}
SIDE = {
    "shoulder_front": 520.0, "shoulder_rear": 650.0,   # omuz (en geniş) yüksekliği, ön aks -> arka aks
    "crease_inset": 40.0,      # omuz kırılımı gövde genişliğinden bu kadar içeride
    "crease_below_belt": 20.0, # kırılım bel çizgisinin bu kadar altında (cam tabanından dışa inen raf)
    "glass_inset": 190.0,      # cam tabanı (kapı rafının iç kenarı) gövde genişliğinden içeride
    "door_bottom_z": 270.0,    # kapı alt kenarı (yan blueprint)
    "door_bottom_inset": 45.0,
    "sill_inset": 70.0,
}
DOOR = {"x_from": 820.0, "x_to": 2175.0, "stations": 10}
SKIRT = {"x_from": 300.0, "x_to": 2330.0, "stations": 10}
DOOR_GAP = 4.0                 # kapı aralığı (mm)


def hood_z(H, x, y):
    return interp(H, x) - HOOD["edge_drop"] * (y / 745.0) ** 2


def smoothstep(e0, e1, x):
    t = min(1.0, max(0.0, (x - e0) / (e1 - e0)))
    return t * t * (3 - 2 * t)


def shoulder_z(x):
    return SIDE["shoulder_front"] + (SIDE["shoulder_rear"] - SIDE["shoulder_front"]) * min(1.0, max(0.0, x / 2630.0))


def side_lower(x, w, zk, z_end, y_end):
    """Kırılımın altındaki yan yüz (ön çamurluk ve kapıda ortak): omuza yuvarlanır, alta doğru içe kıvrılır."""
    zs = shoulder_z(x)
    return [(w - 15.0, zs + 0.45 * (zk - zs)), (w, zs), (w - 25.0, zs - 0.55 * (zs - z_end)), (y_end, z_end)]


def door_crease(x, w):
    return w - SIDE["crease_inset"], interp(BELT_SIDE, x) - SIDE["crease_below_belt"]


def pack(x, pts):
    return [[round(x, 2), round(y, 2), round(z, 2)] for y, z in pts]


def fender_sections(H, W, B):
    """Ön çamurluk iki yüzey: TEPE (kaput kenarından omuz kırılımına) ve YAN (kırılımdan aşağı). Kırılım teker üstünde
    kabarır; arkada (kapıya yaklaşırken) kapının kırılım çizgisine yumuşakça kavuşur -> çizgi kapıya kesintisiz akar.
    Yan yüz kapı alt kenarı yüksekliğinde biter (altı yan etek / ön tampon)."""
    import math
    F = FENDER
    out = {}
    for i in range(F["stations"]):
        x = F["x_from"] + (F["x_to"] - F["x_from"]) * i / (F["stations"] - 1)
        yh = interp(HOOD_EDGE_PLAN, x)
        zh = hood_z(H, x, yh)
        w = interp(W, x)
        m = 5.0 + F["muscle"] * math.exp(-((x - F["muscle_x"]) / F["muscle_len"]) ** 2)
        t = smoothstep(F["to_door_from"], DOOR_CUT_X[0], x)
        yd, zd = door_crease(x, w)
        yk = yh + 0.45 * (w - yh) + t * (yd - (yh + 0.45 * (w - yh)))
        zk = zh + m + t * (zd - (zh + m))
        zb = max(SIDE["door_bottom_z"], interp(B, x))
        out[f"camurluk_tepe_k{i:02d}"] = pack(x, [(yh - 40.0, zh - 3.0), (yh, zh), (yk, zk)])
        out[f"camurluk_yan_k{i:02d}"] = pack(x, [(yk, zk)] + side_lower(x, w, zk, zb, w - SIDE["door_bottom_inset"]))
    return out


def door_sections(W):
    """Kapı iki yüzey: RAF (cam tabanından kırılıma, neredeyse yatay) ve YÜZ (kırılımdan kapı alt kenarına)."""
    D = DOOR
    out = {}
    for i in range(D["stations"]):
        x = D["x_from"] + (D["x_to"] - D["x_from"]) * i / (D["stations"] - 1)
        w = interp(W, x)
        yk, zk = door_crease(x, w)
        out[f"kapi_raf_k{i:02d}"] = pack(x, [(w - SIDE["glass_inset"], interp(BELT_SIDE, x)),
                                             ((w - SIDE["glass_inset"] + yk) / 2, zk + 8.0), (yk, zk)])
        out[f"kapi_yan_k{i:02d}"] = pack(x, [(yk, zk)] + side_lower(x, w, zk, SIDE["door_bottom_z"],
                                                                    w - SIDE["door_bottom_inset"]))
    return out


def skirt_sections(W, B):
    """Yan etek: kapı alt kenarından (keskin kırılım) aşağı, hafif içe kıvrık; iki davlumbaz arasında."""
    S = SKIRT
    out = {}
    for i in range(S["stations"]):
        x = S["x_from"] + (S["x_to"] - S["x_from"]) * i / (S["stations"] - 1)
        w, b = interp(W, x), interp(B, x)
        y0 = w - SIDE["door_bottom_inset"]
        out[f"etek_k{i:02d}"] = pack(x, [(y0, SIDE["door_bottom_z"]), (y0 - 8.0, (SIDE["door_bottom_z"] + b) / 2),
                                         (w - SIDE["sill_inset"], b)])
    return out


WINDSHIELD = {"x_from": 700.0, "x_to": 1540.0, "stations": 10, "half_width": 790.0}
PILLAR = {"width": 70.0, "drop": 35.0, "stations": 9}


def windshield_sections(H):
    """Ön cam: kaputun enine kavisini sürdürür (cam tabanı kaput arka kenarına uyar); cowl, A sütunu ve üst çerçeve
    duvarlarıyla kesilir. Kesitler sabit x'te, orta çizgiden A sütununun dışına kadar."""
    out = {}
    n = WINDSHIELD["stations"]
    for i in range(n):
        x = WINDSHIELD["x_from"] + (WINDSHIELD["x_to"] - WINDSHIELD["x_from"]) * i / (n - 1)
        ys = [WINDSHIELD["half_width"] * j / 5 for j in range(6)]
        out[f"cam_on_k{i:02d}"] = pack(x, [(y, hood_z(H, x, y)) for y in ys])
    return out


def pillar_sections(H):
    """A sütunu: cam kenarından dışa ve aşağı kıvrılan şerit (opak). İç kenarı cam kenarıyla aynı çizgi."""
    out = {}
    n = PILLAR["stations"]
    x0, x1 = A_PILLAR_PLAN[0][0], A_PILLAR_PLAN[-1][0]
    for i in range(n):
        x = x0 + (x1 - x0) * i / (n - 1)
        ya = interp(A_PILLAR_PLAN, x)
        zg = hood_z(H, x, ya)
        w, d = PILLAR["width"], PILLAR["drop"]
        out[f"a_sutun_k{i:02d}"] = pack(x, [(ya, zg), (ya + 0.5 * w, zg - 0.2 * d), (ya + w, zg - d)])
    return out


ROOF = {"x_from": 1460.0, "x_to": 2940.0, "stations": 12, "drop_front": 63.0, "drop_rear": 40.0}
SIDE_GLASS = {"x_from": 1080.0, "stations": 10, "bulge": 8.0}  # öncesinde A sütunu bel çizgisinin altında


def roof_edge(H, x):
    """Tavan yan kenarı (y, z): planda ROOF_EDGE_PLAN, yükseklikte orta çizgiden 'drop' kadar aşağıda."""
    t = smoothstep(ROOF["x_from"], ROOF_REAR_X, x)
    return interp(ROOF_EDGE_PLAN, x), interp(H, x) - (ROOF["drop_front"] + t * (ROOF["drop_rear"] - ROOF["drop_front"]))


def roof_sections(H):
    """Yumuşak tavan: ortası düz, kenarı yuvarlak; yan kenarın dışına taşar (kenar duvarıyla kesilir)."""
    out = {}
    n = ROOF["stations"]
    for i in range(n):
        x = ROOF["x_from"] + (ROOF["x_to"] - ROOF["x_from"]) * i / (n - 1)
        h = interp(H, x)
        yr, zr = roof_edge(H, x)
        d = h - zr
        out[f"tavan_k{i:02d}"] = pack(x, [(0.0, h), (0.5 * yr, h - 0.2 * d), (0.85 * yr, h - 0.55 * d), (yr, zr),
                                         (yr + 40.0, zr - 45.0)])
    return out


def side_glass_sections(H, W):
    """Yan cam: kapı rafının iç kenarından (cam tabanı, bel çizgisi) yukarı, içe yatık; üst kenar önde A sütununun dış
    kenarı, arkada tavan kenarı. Ortası hafif dışa bombeli."""
    out = {}
    n = SIDE_GLASS["stations"]
    for i in range(n):
        x = SIDE_GLASS["x_from"] + (SIDE_GLASS_REAR_X - SIDE_GLASS["x_from"]) * i / (n - 1)
        w = interp(W, x)
        y0, z0 = w - SIDE["glass_inset"], interp(BELT_SIDE, x)
        if x <= A_PILLAR_PLAN[-1][0]:
            ya = interp(A_PILLAR_PLAN, x)
            y1, z1 = ya + PILLAR["width"], hood_z(H, x, ya) - PILLAR["drop"]
        else:
            y1, z1 = roof_edge(H, x)
        ym, zm = (y0 + y1) / 2 + SIDE_GLASS["bulge"], (z0 + z1) / 2
        out[f"yan_cam_k{i:02d}"] = pack(x, [(y0, z0), (ym, zm), (y1, z1)])
    return out


HAUNCH = {"x_from": 2100.0, "x_to": 3570.0, "stations": 16, "to_deck": (2900.0, 3100.0)}
DECK = {"x_from": 2880.0, "x_to": 3620.0, "stations": 10, "crown": 40.0}
SOFT_SIDE = {"stations": 8}


def deck_z(H, x, y):
    return interp(H, x) - DECK["crown"] * (y / 650.0) ** 2


def haunch_sections(H, W, B):
    """Arka omuz iki yüzey (kapı gibi): TEPE = cam tabanı hizasından kırılıma uzanan raf (bagaj bölgesinde iç kenarı
    bagaj kapağı kenarına doğru genişler) ve YAN = kırılımdan aşağı (arka davlumbazla kesilir). Kırılım bel çizgisini
    izler: kapıdan kesintisiz gelir, stop lambasına doğru kıvrılıp iner."""
    out = {}
    n = HAUNCH["stations"]
    for i in range(n):
        x = HAUNCH["x_from"] + (HAUNCH["x_to"] - HAUNCH["x_from"]) * i / (n - 1)
        w = interp(W, x)
        yk, zk = door_crease(x, w)
        zk = min(zk, interp(H, x) - 15.0)              # kuyrukta kırılım bagaj ortasının üstüne çıkmasın
        t = smoothstep(*HAUNCH["to_deck"], x)
        yd = interp(DECK_EDGE_PLAN, x) - 30.0          # bagaj kenarı duvarıyla kesilecek payla
        y_in = (w - SIDE["glass_inset"]) + t * (yd - (w - SIDE["glass_inset"]))
        z_in = interp(BELT_SIDE, x) + t * (deck_z(H, x, yd) - interp(BELT_SIDE, x))
        y_in = min(y_in, yk - 30.0)
        zb = max(SIDE["door_bottom_z"], interp(B, x) + 20.0)
        out[f"omuz_tepe_k{i:02d}"] = pack(x, [(y_in, z_in), ((y_in + yk) / 2, max(z_in, zk) + 6.0), (yk, zk)])
        out[f"omuz_yan_k{i:02d}"] = pack(x, [(yk, zk)] + side_lower(x, w, zk, zb, w - SIDE["door_bottom_inset"]))
    return out


def deck_sections(H):
    """Bagaj kapağı: tam genişlik tek yüzey (orta çizgide birleştirme gerekmez); tavan arka ucu ve iki bagaj kenarı
    duvarıyla kesilir."""
    out = {}
    n = DECK["stations"]
    for i in range(n):
        x = DECK["x_from"] + (DECK["x_to"] - DECK["x_from"]) * i / (n - 1)
        ys = [-700.0, -560.0, -400.0, -200.0, 0.0, 200.0, 400.0, 560.0, 700.0]   # tam genişlik, tek parça
        out[f"bagaj_k{i:02d}"] = pack(x, [(y, deck_z(H, x, abs(y))) for y in ys])
    return out


def soft_side_sections(H, W):
    """Tavanın yan kumaşı: yan camın arkasında tavan kenarından cam tabanı hizasına (bel) iner; arkada sıfıra kapanır."""
    out = {}
    n = SOFT_SIDE["stations"]
    for i in range(n):
        x = SIDE_GLASS_REAR_X + (ROOF_REAR_X - SIDE_GLASS_REAR_X) * i / (n - 1)
        y1, z1 = roof_edge(H, x)
        y0, z0 = interp(W, x) - SIDE["glass_inset"], interp(BELT_SIDE, x)
        z1 = max(z1, z0 + 2.0)
        out[f"tavan_yan_k{i:02d}"] = pack(x, [(y0, z0), ((y0 + y1) / 2 + 6.0, (z0 + z1) / 2), (y1, z1)])
    return out


def hood_sections(H):
    out = {}
    n, x0, x1 = HOOD["stations"], HOOD["x_from"], HOOD["x_to"]
    for i in range(n):
        x = x0 + (x1 - x0) * i / (n - 1)
        h = interp(H, x)
        ys = [HOOD["half_width"] * j / 6 for j in range(7)]
        # bombe: kenara doğru karesel düşüş; kaput kenarından (≈745) sonra da aynı eğriyle devam eder (kesilecek kısım)
        out[f"kaput_k{i:02d}"] = [[round(x, 2), round(y, 2), round(h - HOOD["edge_drop"] * (y / 745.0) ** 2, 2)]
                                  for y in ys]
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    a = ap.parse_args()
    root = Path(a.folder)
    d = json.loads((root / "contours.json").read_text(encoding="utf-8"))
    H = [(p[0], p[2]) for p in d["curves3d"]["side_top"]]

    W = [(p[0], p[1]) for p in d["curves3d"]["plan_outline"]]
    B = sorted((p[0], p[2]) for k in ("bottom_front", "bottom_sill", "bottom_rear") for p in d["curves3d"][k])
    c = {}
    c.update(hood_sections(H))
    c.update(fender_sections(H, W, B))
    c.update(door_sections(W))
    c.update(skirt_sections(W, B))
    c.update(windshield_sections(H))
    c.update(pillar_sections(H))
    c.update(roof_sections(H))
    c.update(side_glass_sections(H, W))
    c.update(haunch_sections(H, W, B))
    c.update(deck_sections(H))
    c.update(soft_side_sections(H, W))
    c["bagaj_kenar_plan"] = [[round(x, 1), round(y, 1), 0.0] for x, y in extend(DECK_EDGE_PLAN, 200, 300)]
    c["kapi_arka_omuz_plan"] = [[DOOR_CUT_X[1] + DOOR_GAP / 2, -1300.0, 0.0], [DOOR_CUT_X[1] + DOOR_GAP / 2, 1300.0, 0.0]]
    c["tavan_kenar_plan"] = [[round(x, 1), round(y, 1), 0.0] for x, y in extend(ROOF_EDGE_PLAN, 200, 200)]
    c["tavan_arka_plan"] = [[ROOF_REAR_X, -1300.0, 0.0], [ROOF_REAR_X, 1300.0, 0.0]]
    c["a_sutun_plan"] = [[round(x, 1), round(y, 1), 0.0] for x, y in extend(A_PILLAR_PLAN, 200, 200)]
    header_full = [(x, -y) for x, y in reversed(HEADER_PLAN[1:])] + HEADER_PLAN
    c["cam_ust_plan"] = [[round(x, 1), round(y, 1), 0.0] for x, y in extend(header_full, 200, 200)]
    # kırılım kılavuzları: iki komşu yüzeyin loft'u aynı kılavuzu kullanır -> ortak kenar birebir aynı eğri
    for pre, src, idx in (("camurluk", "camurluk_tepe", -1), ("kapi", "kapi_raf", -1), ("omuz", "omuz_tepe", -1)):
        c[f"{pre}_kirilim"] = [c[k][idx] for k in sorted(k for k in c if re.fullmatch(rf"{src}_k\d\d", k))]
    # kapı kesim çizgileri; kapı aralığı için çamurluk ve kapı ayrı duvarlarla (DOOR_GAP kadar aralıklı) kesilir
    for tag, xc in (("kapi_on_camurluk", DOOR_CUT_X[0] - DOOR_GAP / 2), ("kapi_on_kapi", DOOR_CUT_X[0] + DOOR_GAP / 2),
                    ("kapi_arka_kapi", DOOR_CUT_X[1] - DOOR_GAP / 2)):
        c[f"{tag}_plan"] = [[xc, -1300.0, 0.0], [xc, 1300.0, 0.0]]
    # kesici duvarlar için plan çizgileri (z = 0 düzleminde; Z boyunca uzatılır)
    c["kaput_kenar_plan"] = [[round(x, 1), round(y, 1), 0.0] for x, y in extend(HOOD_EDGE_PLAN, 200, 200)]
    cowl_full = [(x, -y) for x, y in reversed(COWL_PLAN[1:])] + COWL_PLAN
    c["cowl_plan"] = [[round(x, 1), round(y, 1), 0.0] for x, y in extend(cowl_full, 150, 150)]
    # iskelet (görsel referans, 3D): kaput kenarı, bel çizgisi, kapı kesimleri
    c["kar_kaput_kenar"] = [[x, y, round(interp(H, x) - HOOD["edge_drop"] * (y / 745.0) ** 2, 1)]
                            for x, y in HOOD_EDGE_PLAN]
    c["kar_bel"] = [[x, round(interp(W, x) - 200.0 if 900 < x < 2900 else interp(W, x) - 40.0, 1), z]
                    for x, z in BELT_SIDE]
    for tag, xc in zip(("on", "arka"), DOOR_CUT_X):
        wy = interp(W, xc)
        c[f"kar_kapi_{tag}"] = [[xc, round(wy, 1), interp(BELT_SIDE, xc)], [xc, round(wy - 70, 1), 270.0]]
    out = {"note": "karakter çizgileri blueprint'ten elle okundu; bkz. car_panels.py", "hood": HOOD, "fender": FENDER, "side": SIDE,
           "wheels": d["wheels"], "curves3d": c}
    (root / "panels.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(len(c), "eğri ->", root / "panels.json")


if __name__ == "__main__":
    main()
