"""Blueprint (çizgi çizimi) görsellerinden siluet konturu çıkarma ve mm'ye ölçekleme.

Yalnızca Pillow kullanır (numpy/OpenCV gerekmez; blueprint'ler küçük). Akış:
1. Gri ton → eşik → çizgi maskesi; küçük boşlukları kapatmak için çizgiler kalınlaştırılır.
2. Görüntü kenarlarından taşma doldurma (flood fill): araca ulaşamayan beyaz alan = dış.
3. Dış olmayan her piksel = araç (çizgiler + iç). Her sütunda en üst/en alt araç pikseli siluet profilidir.

Koordinat sistemi (araç): x = ön aks merkezinden geriye doğru mm, y = sağa (orta düzlem 0), z = yerden yukarı mm.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageOps

OUTSIDE = 128


@dataclass
class Silhouette:
    width: int
    height: int
    top: list[int | None]       # sütun başına en üst araç pikseli (görüntü y'si, aşağı artar)
    bottom: list[int | None]    # sütun başına en alt araç pikseli
    left: list[int | None] = field(default_factory=list)   # satır başına en sol araç pikseli
    right: list[int | None] = field(default_factory=list)  # satır başına en sağ araç pikseli

    @property
    def x_range(self) -> tuple[int, int]:
        cols = [i for i, t in enumerate(self.top) if t is not None]
        return cols[0], cols[-1]

    @property
    def y_range(self) -> tuple[int, int]:
        rows = [j for j, l in enumerate(self.left) if l is not None]
        return rows[0], rows[-1]


def ground_row(path: str | Path, threshold: int = 200, cover: float = 0.6) -> int | None:
    """Alt kenardaki yer çizgisi (genişliğin `cover` oranından fazlası koyu olan en alttaki satır, alttan 3 satır içinde)."""
    g = ImageOps.grayscale(Image.open(path))
    w, h = g.size
    px = g.load()
    for y in range(h - 1, h - 4, -1):
        if sum(1 for x in range(w) if px[x, y] < threshold) > cover * w:
            return y
    return None


def car_mask(path: str | Path, threshold: int = 200, close: int = 3, drop_ground: bool = True) -> Image.Image:
    """Araç maskesi: 255 = araç (çizgi ya da iç), 0 = dış. drop_ground: alt kenardaki yer çizgisini siler
    (yoksa tekerlerin arası da 'araç' sayılır)."""
    g = ImageOps.grayscale(Image.open(path))
    lines = g.point(lambda v: 0 if v < threshold else 255)  # çizgi siyah
    gr = ground_row(path, threshold) if drop_ground else None
    if gr is not None:
        # yalnız yer çizgisi satır(lar)ı silinir; bir üst satır silinirse tekerin alt yayı açılıp içi 'dış' olabilir
        ImageDraw.Draw(lines).rectangle([0, gr, lines.width - 1, lines.height - 1], fill=255)
    if close > 1:
        lines = lines.filter(ImageFilter.MinFilter(close))   # siyahı kalınlaştır = boşlukları kapat
    w, h = lines.size
    px = lines.load()
    seeds = [(x, 0) for x in range(w)] + [(x, h - 1) for x in range(w)] + \
            [(0, y) for y in range(h)] + [(w - 1, y) for y in range(h)]
    for sx, sy in seeds:
        if px[sx, sy] == 255:
            ImageDraw.floodfill(lines, (sx, sy), OUTSIDE)
    mask = lines.point(lambda v: 0 if v == OUTSIDE else 255)
    if close > 1:
        mask = mask.filter(ImageFilter.MaxFilter(close))  # kalınlaştırmayı geri al (dış sınır)
        mask = mask.filter(ImageFilter.MinFilter(close))
    return mask


def silhouette(mask: Image.Image) -> Silhouette:
    w, h = mask.size
    px = mask.load()
    top, bottom = [None] * w, [None] * w
    left, right = [None] * h, [None] * h
    for x in range(w):
        ys = [y for y in range(h) if px[x, y]]
        if ys:
            top[x], bottom[x] = ys[0], ys[-1]
    for y in range(h):
        xs = [x for x in range(w) if px[x, y]]
        if xs:
            left[y], right[y] = xs[0], xs[-1]
    return Silhouette(w, h, top, bottom, left, right)


def wheel_centers_x(sil: Silhouette, margin: int = 5, rise: int = 3) -> tuple[float, float]:
    """Yan görünüşte teker merkezlerinin x'i. Tekerin eşik (marşpiyel) çizgisinin altında kalan kısmı alt profilde bir
    'çukur' oluşturur; çukur dairenin simetrik bir kirişidir, orta noktası teker merkezinin x'idir.
    Taban seviyesi = alt profilin medyanı; en uzun iki çukur (taban + rise pikselden aşağı) alınır."""
    xs = [x for x in range(margin, sil.width - margin) if sil.bottom[x] is not None]
    base = sorted(sil.bottom[x] for x in xs)[len(xs) // 2]
    runs, cur = [], []
    for x in xs:
        if sil.bottom[x] >= base + rise:
            cur.append(x)
        elif cur:
            runs.append(cur); cur = []
    if cur:
        runs.append(cur)
    runs = sorted(sorted(runs, key=len)[-2:])
    if len(runs) < 2:
        raise ValueError("İki teker çukuru bulunamadı.")
    return tuple((r[0] + r[-1]) / 2 for r in runs)


def overlay(path: str | Path, curves: list[list[tuple[float, float]]], out: str | Path, scale: int = 2,
            colors=("red", "blue", "green", "orange")) -> Path:
    """Konturları büyütülmüş görüntünün üstüne çizer (görsel doğrulama)."""
    im = Image.open(path).convert("RGB")
    im = im.resize((im.width * scale, im.height * scale), Image.LANCZOS)
    d = ImageDraw.Draw(im)
    for k, c in enumerate(curves):
        pts = [(x * scale, y * scale) for x, y in c]
        if len(pts) > 1:
            d.line(pts, fill=colors[k % len(colors)], width=2)
    out = Path(out)
    im.save(out)
    return out


def smooth(pts: list[list[float]], window: int = 3) -> list[list[float]]:
    """Piksel basamaklarını yumuşatır: her koordinatın kayan ortalaması (uç noktalar korunur)."""
    if window < 2 or len(pts) <= window:
        return [list(p) for p in pts]
    h = window // 2
    out = [list(pts[0])]
    for i in range(1, len(pts) - 1):
        a, b = max(0, i - h), min(len(pts), i + h + 1)
        out.append([sum(p[d] for p in pts[a:b]) / (b - a) for d in range(len(pts[0]))])
    out.append(list(pts[-1]))
    return out


def simplify(pts: list[list[float]], tol: float) -> list[list[float]]:
    """Douglas–Peucker: eğriden en fazla `tol` sapacak şekilde nokta seyreltme (spline az noktayla daha düzgün olur)."""
    if len(pts) < 3:
        return [list(p) for p in pts]

    def dist(p, a, b):
        ab = [b[i] - a[i] for i in range(len(a))]
        ap = [p[i] - a[i] for i in range(len(a))]
        L2 = sum(x * x for x in ab)
        if L2 == 0:
            return sum(x * x for x in ap) ** 0.5
        t = max(0.0, min(1.0, sum(ap[i] * ab[i] for i in range(len(a))) / L2))
        return sum((ap[i] - t * ab[i]) ** 2 for i in range(len(a))) ** 0.5

    keep = [False] * len(pts)
    keep[0] = keep[-1] = True
    stack = [(0, len(pts) - 1)]
    while stack:
        i, j = stack.pop()
        k, dmax = None, tol
        for m in range(i + 1, j):
            d = dist(pts[m], pts[i], pts[j])
            if d > dmax:
                k, dmax = m, d
        if k is not None:
            keep[k] = True
            stack += [(i, k), (k, j)]
    return [list(p) for p, kp in zip(pts, keep) if kp]


# ============================================================ araç blueprint'i: uçtan uca çıkarım
def despike(vals: list, bad) -> list:
    """bad(i) olan sütunları (ayna gibi çıkıntılar) komşu iyi değerlerden doğrusal enterpolasyonla doldurur."""
    out = list(vals)
    n = len(vals)
    i = 0
    while i < n:
        if bad(i):
            j = i
            while j < n and bad(j):
                j += 1
            a, b = i - 1, j
            if a >= 0 and b < n:
                for k in range(i, j):
                    out[k] = vals[a] + (vals[b] - vals[a]) * (k - a) / (b - a)
            i = j
        else:
            i += 1
    return out


def vehicle_curves3d(res: dict, window: int, tol: float) -> dict:
    """CATIA'ya aktarılacak 3D referans eğrileri (yumuşatılmış, seyreltilmiş). Yan görünüş eğrileri y = 0, üst görünüş
    z = 0 düzleminde (blueprint'i 3D'ye yerleştirmek gibi)."""
    def prep(pts2, to3):
        return [[round(c, 2) for c in to3(p)] for p in simplify(smooth(pts2, window), tol)]

    out = {"side_top": prep(res["side_top"], lambda p: (p[0], 0.0, p[1]))}
    wheels = [(w["x"], w["radius"]) for w in res["wheels"].values()]
    clear = lambda x: all(abs(x - cx) > r + 30 for cx, r in wheels)  # noqa: E731 - teker çukurları atlanır
    segs, cur = [], []
    for p in res["side_bottom"]:
        if p[1] < 20:  # görüntü kenarı sütunu yer çizgisine değiyor (artefakt)
            continue
        if clear(p[0]):
            cur.append(p)
        elif cur:
            segs.append(cur)
            cur = []
    if cur:
        segs.append(cur)
    for name, seg in zip(("bottom_front", "bottom_sill", "bottom_rear"), [s_ for s_ in segs if len(s_) > 2]):
        out[name] = prep(seg, lambda p: (p[0], 0.0, p[1]))
    out["plan_outline"] = prep(res["half_width"], lambda p: (p[0], p[1], 0.0))
    return out


def extract_vehicle(side_path, top_path, out_dir, wheelbase: float | None = None, length: float | None = None,
                    step: int = 3, window: int = 7, tol: float = 5.0) -> dict:
    """Yan + üst görünüş çizgi çiziminden (burun solda, araç görüntüyü uçtan uca dolduruyor) mm cinsinden siluet
    eğrileri. Ölçek aks mesafesinden (wheelbase) ya da toplam boydan (length). out_dir'e contours.json ve doğrulama
    bindirmeleri (ov_side.png, ov_top.png) yazar; sonucu döndürür.
    Koordinatlar: x = ön aks merkezinden geriye, y = sağa (orta düzlem 0), z = yerden yukarı (mm)."""
    import json

    if not wheelbase and not length:
        raise ValueError("Ölçek için wheelbase ya da length gerekli.")
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    gr = ground_row(side_path)
    side = silhouette(car_mask(side_path))
    fx, rx = wheel_centers_x(side)
    x0, x1 = side.x_range
    k = wheelbase / (rx - fx) if wheelbase else length / (x1 - x0 + 1)
    ground = (gr if gr is not None else side.height) - 1

    def X(px):
        return round((px - fx) * k, 1)

    def Z(py):
        return round((ground - py) * k, 1)

    cols = range(x0, x1 + 1, step)
    side_top = [[X(x), Z(side.top[x])] for x in cols if side.top[x] is not None]
    side_bottom = [[X(x), Z(side.bottom[x])] for x in cols if side.bottom[x] is not None]
    xs = [x for x in range(5, side.width - 5) if side.bottom[x] is not None]
    base = sorted(side.bottom[x] for x in xs)[len(xs) // 2]
    radii = []
    for cx in (fx, rx):  # teker yarıçapı: çukur kirişi ve derinliğinden (r = (c² + s²) / 2s)
        run = [x for x in xs if abs(x - cx) < 80 and side.bottom[x] >= base + 3]
        c = (run[-1] - run[0]) / 2
        s = max(side.bottom[x] for x in run) - base
        radii.append(round((c * c + s * s) / (2 * s) * k, 1))

    top = silhouette(car_mask(top_path, drop_ground=False))
    t0, t1 = top.x_range
    tops = [top.top[x] for x in range(top.width)]
    bots = [top.bottom[x] for x in range(top.width)]
    # aynalar orta bölgede (boyun %30–70'i) gövde çizgisinden taşan çıkıntılar: atılıp enterpolasyonla doldurulur
    zone = range(int(0.3 * top.width), int(0.7 * top.width))
    mt = sorted(tops[i] for i in zone)[len(zone) // 2]
    mb = sorted(bots[i] for i in zone)[len(zone) // 2]
    mirror = lambda i: i in zone and (tops[i] < mt - 2 or bots[i] > mb + 2)  # noqa: E731
    bad = lambda i: any(mirror(j) for j in range(max(0, i - 3), min(top.width, i + 4)))  # noqa: E731
    tops_c, bots_c = despike(tops, bad), despike(bots, bad)
    sx = (x1 - x0) / (t1 - t0)  # üst görünüş x'i yan görünüşle hizalanır (iki görünüşte de araç uçtan uca)
    centre = sorted((tops_c[x] + bots_c[x]) / 2 for x in range(t0, t1 + 1))[(t1 - t0) // 2]
    half_width = [[X(x0 + (x - t0) * sx), round((bots_c[x] - tops_c[x]) / 2 * k * sx, 1)]
                  for x in range(t0, t1 + 1, step)]
    wb = round((rx - fx) * k, 1)
    res = {
        "units": "mm", "axes": "x: ön akstan geriye, y: sağa, z: yerden yukarı",
        "scale_mm_per_px": round(k, 4), "wheelbase": wb,
        "measured": {
            "length": round((x1 - x0 + 1) * k), "height": max(z for _, z in side_top),
            "width_no_mirrors": round(2 * max(w for _, w in half_width)),
            "width_with_mirrors": round((max(b for b in bots if b is not None) - min(t for t in tops if t is not None) + 1) * k * sx),
            "front_overhang": -X(x0), "rear_overhang": round(X(x1) - wb, 1),
            "top_view_centre_px": centre, "top_view_x_stretch": round(sx, 4),
        },
        "wheels": {"front": {"x": 0.0, "radius": radii[0]}, "rear": {"x": wb, "radius": radii[1]}},
        # blueprint_zoom için piksel <-> mm eşlemesi
        "sources": {"side": str(Path(side_path)), "top": str(Path(top_path))},
        "pixels": {"front_axle_x": fx, "ground_row": ground, "top_centre_row": centre, "side_x0": x0, "top_x0": t0,
                   "top_stretch": sx},
        "side_top": side_top, "side_bottom": side_bottom, "half_width": half_width,
    }
    res["curves3d"] = vehicle_curves3d(res, window, tol)
    (out_dir / "contours.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    overlay(side_path, [[(x, side.top[x]) for x in cols if side.top[x] is not None],
                        [(x, side.bottom[x]) for x in cols if side.bottom[x] is not None],
                        [(fx, 0), (fx, side.height)], [(rx, 0), (rx, side.height)]], out_dir / "ov_side.png")
    overlay(top_path, [[(x, tops_c[x]) for x in range(t0, t1 + 1)], [(x, bots_c[x]) for x in range(t0, t1 + 1)],
                       [(t0, centre), (t1, centre)]], out_dir / "ov_top.png")
    return res


def zoom_view(res: dict, view: str, x_range, v_range, out, grid_mm: float = 50.0, long_edge: int = 1100) -> Path:
    """Blueprint'in bir bölgesini mm ızgarasıyla büyütür. view 'side' (x, z) ya da 'top' (x, y: orta çizgiden pozitif
    taraf yukarıda). Aralıklar mm; v_range verilmezse görünüşün tam yüksekliği."""
    import math

    k, px = res["scale_mm_per_px"], res["pixels"]
    im = Image.open(res["sources"][view]).convert("RGB")
    if view == "side":
        def to_px(xm):
            return px["front_axle_x"] + xm / k

        def to_py(vm):
            return px["ground_row"] - vm / k
        ref_row = px["ground_row"]
    else:
        def to_px(xm):
            return px["top_x0"] + (px["front_axle_x"] + xm / k - px["side_x0"]) / px["top_stretch"]

        def to_py(vm):
            return px["top_centre_row"] - vm / k
        ref_row = px["top_centre_row"]
    xa, xb = sorted(x_range)
    if v_range is None:
        ya_px, yb_px = 0, im.height
    else:
        va, vb = sorted(v_range)
        ya_px, yb_px = to_py(vb), to_py(va)
    box = [max(0, int(to_px(xa))), max(0, int(ya_px)), min(im.width, int(to_px(xb)) + 1), min(im.height, int(yb_px) + 1)]
    if box[2] - box[0] < 4 or box[3] - box[1] < 4:
        raise ValueError("Seçilen bölge görüntünün dışında ya da çok küçük.")
    crop = im.crop(box)
    S = long_edge / max(crop.width, crop.height)
    crop = crop.resize((max(1, round(crop.width * S)), max(1, round(crop.height * S))), Image.LANCZOS)
    d = ImageDraw.Draw(crop)
    xm = math.ceil(xa / grid_mm) * grid_mm
    while xm <= xb:
        X = (to_px(xm) - box[0]) * S
        d.line([(X, 0), (X, crop.height)], fill=(150, 150, 255), width=1)
        d.text((X + 2, crop.height - 12), f"x{xm:g}", fill=(0, 0, 200))
        xm += grid_mm
    v_hi, v_lo = (ref_row - box[1]) * k, (ref_row - box[3]) * k
    lab = "z" if view == "side" else "y"
    vm = math.ceil(v_lo / grid_mm) * grid_mm
    while vm <= v_hi:
        Y = (to_py(vm) - box[1]) * S
        d.line([(0, Y), (crop.width, Y)], fill=(255, 150, 150), width=1)
        d.text((2, Y + 1), f"{lab}{vm:g}", fill=(200, 0, 0))
        vm += grid_mm
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    crop.save(out)
    return out
