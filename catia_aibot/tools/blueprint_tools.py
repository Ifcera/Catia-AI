"""Blueprint hazırlık araçları: siluet çıkarma, mm ızgaralı büyütme, okunan çizgileri kaydetme, kesit ailesi üretme.

CATIA'ya dokunmazlar; yalnız çalışma klasöründeki görselleri okur ve JSON yazarlar. Uzun nokta listeleri dosyada kalır,
modelin bağlamına girmez; CATIA'ya spline_curve(source={file, key}) ile aktarılır.
Koordinatlar: x ön akstan geriye, y sağa, z yerden yukarı (mm).
"""
from __future__ import annotations

import bisect
import json
import math
import re
from pathlib import Path

from .. import blueprint as bp
from ..catia.errors import ToolError
from ..expr import FUNCS, ExprError, evaluate
from .registry import VEC2, VEC3, ToolResult, tool

IMAGES = (".jpg", ".jpeg", ".png", ".bmp", ".webp", ".gif", ".tif", ".tiff")
DEFAULT_CURVES = "blueprint/panels.json"
DEFAULT_CONTOURS = "blueprint/contours.json"
KEY = re.compile(r"^[^\W\d]\w*$")          # eğri adı: anahtar yolunda '.' ve desende '*' özel
RESERVED = {"x", "t", "i", "n", "H", "W", "B", "h", "w", "b", "wb", "rf", "rr", *FUNCS}
PTS2 = {"type": "array", "items": VEC2, "minItems": 2}
NUM = {"type": "number"}


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise ToolError(f"{path.name} okunamadı: {exc}") from None
    if not isinstance(data, dict):
        raise ToolError(f"{path.name} bir JSON nesnesi değil.")
    return data


def _merge_curves(s, file: str, curves: dict, replace_prefix: str | None = None) -> Path:
    """Eğrileri dosyadaki curves3d altına ekler. replace_prefix: aynı ailenin eski kesitleri (sayısı azalmış olabilir) silinir."""
    path = s.resolve_path(file, suffixes=(".json",))
    data = _read_json(path) if path.exists() else {}
    old = data.setdefault("curves3d", {})
    if not isinstance(old, dict):
        raise ToolError(f"{path.name} içindeki curves3d bir nesne değil.")
    if replace_prefix:
        fam = re.compile(re.escape(replace_prefix) + r"_(k\d+|kilavuz\d+)$")
        for k in [k for k in old if fam.match(k)]:
            del old[k]
    old.update(curves)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return path


def _rel(s, path: Path) -> str:
    return Path(path).relative_to(s.workspace).as_posix()


def _check_name(name: str) -> str:
    if not KEY.match(name):
        raise ToolError(f"Geçersiz ad: {name!r}", hint="Yalnız harf, rakam ve alt çizgi; rakamla başlamasın.")
    return name


@tool(
    "blueprint_contours",
    """Araç blueprint'inden (yan + üst çizgi çizim, burun solda) mm ölçekli siluet, teker ve en/boy/yükseklik çıkarır; contours.json'a yazar, bindirme görüntülerini döndürür. Ölçek: wheelbase (yeğ) ya da length.""",
    {"properties": {"side": {"type": "string", "description": "Görsel yolu, ör. attachments/yan.jpg"}, "top": {"type": "string"},
                    "wheelbase": NUM, "length": NUM, "out": {"type": "string", "description": "Klasör (blueprint)"},
                    "smooth": {"type": "integer", "minimum": 1, "maximum": 51}, "tol": {"type": "number", "exclusiveMinimum": 0}},
     "required": ["side", "top"]},
    mutating=False, category="blueprint", needs_catia=False,
)
def blueprint_contours(s, side, top, wheelbase=None, length=None, out="blueprint", smooth=7, tol=5.0):
    if not (wheelbase and wheelbase > 0 or length and length > 0):
        raise ToolError("Ölçek için wheelbase ya da length (mm) gerekli.", hint="Araç modelinin aks mesafesini kullanıcıdan isteyin.")
    paths = [s.resolve_path(p, must_exist=True) for p in (side, top)]
    out_dir = s.resolve_path(out)
    if out_dir.is_file():
        raise ToolError(f"'{out}' bir dosya; klasör adı verin.")
    try:
        res = bp.extract_vehicle(*paths, out_dir, wheelbase=wheelbase, length=length, window=smooth, tol=tol)
    except (ValueError, IndexError, TypeError, ZeroDivisionError, OSError) as exc:
        raise ToolError(f"Siluet çıkarılamadı: {exc}",
                        hint="Görseller beyaz zeminde koyu çizgi, tek görünüş, burun solda ve kenardan kenara kırpılmış olmalı.") from None
    data = {"file": _rel(s, out_dir / "contours.json"), "scale_mm_per_px": res["scale_mm_per_px"], "wheelbase": res["wheelbase"],
            "measured": res["measured"], "wheels": res["wheels"],
            "curves": {f"curves3d.{k}": len(v) for k, v in res["curves3d"].items()},
            "note": "Kırmızı/mavi çizgiler çizimin dış hattına oturmuyorsa sonucu kullanmayın."}
    return ToolResult(data, [out_dir / "ov_side.png", out_dir / "ov_top.png"])


@tool(
    "blueprint_zoom",
    """Blueprint'in bir bölgesini mm ızgarasıyla büyütür; panel çizgilerinin koordinatını okumak için. view side (x,z) | top (x,y).""",
    {"properties": {"view": {"enum": ["side", "top"]}, "x_range": VEC2, "v_range": VEC2, "grid_mm": {"type": "number", "exclusiveMinimum": 0},
                    "contours": {"type": "string"}}, "required": ["view", "x_range"]},
    mutating=False, category="blueprint", needs_catia=False,
)
def blueprint_zoom(s, view, x_range, v_range=None, grid_mm=50.0, contours=DEFAULT_CONTOURS):
    path = s.resolve_path(contours, must_exist=True)
    res = _read_json(path)
    if "pixels" not in res or view not in res.get("sources", {}):
        raise ToolError(f"{path.name} blueprint_contours çıktısı değil.", hint="Önce blueprint_contours çalıştırın.")
    res["sources"] = {k: str(s.resolve_path(v, must_exist=True)) for k, v in res["sources"].items()}  # klasör dışı okunmaz
    span = max(abs(r[1] - r[0]) for r in (x_range, v_range) if r)
    if span / grid_mm > 60:
        raise ToolError(f"Izgara çok sık: {span:g} mm / {grid_mm:g} mm.", hint="Bölgeyi daraltın ya da grid_mm'yi büyütün.")
    n = 1
    while (out := path.parent / f"zoom_{view}_{n:02d}.png").exists():
        n += 1
    try:
        bp.zoom_view(res, view, x_range, v_range, out, grid_mm)
    except (ValueError, OSError) as exc:
        raise ToolError(f"Büyütülemedi: {exc}") from None
    return ToolResult({"view": view, "x_range": sorted(x_range), "v_range": sorted(v_range) if v_range else None, "grid_mm": grid_mm}, [out])


def extend(pts, before: float, after: float) -> list[list[float]]:
    """Açık çizgiyi uçlarından teğet yönünde uzatır (kesici duvar yüzeyi tamamen kessin)."""
    def out(a, b, d):
        L = math.dist(a, b)
        if L == 0:
            raise ToolError("Çizginin uç noktaları üst üste.")
        return [b[k] + (b[k] - a[k]) / L * d for k in range(2)]

    pts = [list(map(float, p)) for p in pts]
    return ([out(pts[1], pts[0], before)] if before else []) + pts + ([out(pts[-2], pts[-1], after)] if after else [])


def mirrored(pts: list, axis: int = 0) -> list:
    """Orta çizgiden dışa giden yarıyı −y…+y bütününe tamamlar (y'nin yeri: axis). Orta nokta bir kez yazılır."""
    if any(p[axis] < -1e-6 for p in pts):
        raise ToolError("Simetrik tamamlama için noktalar y ≥ 0 tarafında olmalı.")
    if pts[0][axis] > pts[-1][axis]:
        pts = pts[::-1]
    left = [[-c if k == axis else c for k, c in enumerate(p)] for p in reversed(pts) if p[axis] > 1e-6]
    return left + pts


@tool(
    "save_curves",
    """Okunan eğrileri JSON'da curves3d altına yazar (spline_curve source ile kullanılır). curves {ad: [[x,y,z]…]}; plan_lines (z=0, kesici duvar için) {ad: {points [[x,y]…], extend [önce, sonra] mm, mirror_full}}; cut_planes {ad: x} enine kesim çizgisi.""",
    {"properties": {"file": {"type": "string", "description": DEFAULT_CURVES},
                    "curves": {"type": "object", "additionalProperties": {"type": "array", "items": VEC3, "minItems": 2}},
                    "plan_lines": {"type": "object", "additionalProperties": {
                        "type": "object", "properties": {"points": PTS2, "extend": VEC2, "mirror_full": {"type": "boolean"}}, "required": ["points"]}},
                    "cut_planes": {"type": "object", "additionalProperties": NUM}}},
    mutating=False, category="blueprint", needs_catia=False,
)
def save_curves(s, file=DEFAULT_CURVES, curves=None, plan_lines=None, cut_planes=None):
    out: dict[str, list] = {}

    def put(name, pts):
        _check_name(name)
        if name in out:
            raise ToolError(f"'{name}' iki kez verildi.")
        if len(pts) < 2 or any(len(p) != 3 for p in pts):
            raise ToolError(f"'{name}': en az 2 nokta gerekli, her nokta [x, y, z].")
        if any(math.dist(p, q) < 1e-3 for p, q in zip(pts, pts[1:])):
            raise ToolError(f"'{name}': art arda gelen iki nokta aynı.")
        out[name] = [[round(float(c), 2) for c in p] for p in pts]

    for name, pts in (curves or {}).items():
        put(name, pts)
    for name, ln in (plan_lines or {}).items():
        pts = [list(p) for p in ln["points"]]
        if len(pts) < 2 or any(len(p) != 2 for p in pts):
            raise ToolError(f"'{name}': plan çizgisi en az 2 tane [x, y] noktası ister.")
        before, after = ln.get("extend") or (0, 0)
        if ln.get("mirror_full"):  # orta uç uzatılmaz, yoksa çizgi kendi üstüne biner
            if pts[0][1] > pts[-1][1]:
                pts, before, after = pts[::-1], after, before
            pts = mirrored(extend(pts, 0, after), axis=1)
        else:
            pts = extend(pts, before, after)
        put(name, [[x, y, 0.0] for x, y in pts])
    for name, x in (cut_planes or {}).items():
        put(name, [[x, -2000.0, 0.0], [x, 2000.0, 0.0]])
    if not out:
        raise ToolError("curves, plan_lines ya da cut_planes verin.")
    path = _merge_curves(s, file, out)
    return {"file": _rel(s, path), "curves": {f"curves3d.{k}": len(v) for k, v in out.items()}}


def interpolator(pts, name: str = ""):
    """[[x, v]…] → f(x); parça parça doğrusal, dışarıda uç değer."""
    pts = sorted([float(p[0]), float(p[1])] for p in pts)
    if len(pts) < 2:
        raise ToolError(f"'{name}' çizgisi en az 2 nokta ister.")
    xs = [p[0] for p in pts]

    def f(x):
        if x <= xs[0]:
            return pts[0][1]
        if x >= xs[-1]:
            return pts[-1][1]
        k = bisect.bisect_right(xs, x)
        (xa, va), (xb, vb) = pts[k - 1], pts[k]
        return va + (vb - va) * (x - xa) / (xb - xa) if xb > xa else vb

    return f


def contour_functions(res: dict) -> dict:
    """contours.json → h(x) üst çizgi, w(x) yarım genişlik, b(x) alt çizgi (teker boşlukları hariç) ve aks/teker değerleri."""
    c = res.get("curves3d", {})
    bottom = [p for k in ("bottom_front", "bottom_sill", "bottom_rear") for p in c.get(k, [])]
    try:
        out = {"h": interpolator([(p[0], p[2]) for p in c["side_top"]], "side_top"),
               "w": interpolator([(p[0], p[1]) for p in c["plan_outline"]], "plan_outline"),
               "wb": float(res["wheelbase"]), "rf": float(res["wheels"]["front"]["radius"]), "rr": float(res["wheels"]["rear"]["radius"])}
    except (KeyError, TypeError) as exc:
        raise ToolError(f"contours dosyasında eksik alan: {exc}", hint="blueprint_contours çıktısını verin.") from None
    if len(bottom) > 1:
        out["b"] = interpolator([(p[0], p[2]) for p in bottom], "bottom")
    return out


def build_sections(name, x_from, x_to, stations, points, spacing="uniform", funcs=None, lines=None, vars=None,  # noqa: A002
                   full_width=False, guides=None) -> dict[str, list]:
    """Kesit ailesi: her x istasyonunda ifadelerden [x, y, z] noktaları. CATIA ve dosya gerekmez."""
    _check_name(name)
    if x_from == x_to:
        raise ToolError("x_from ve x_to aynı.")
    if len(points) < 2:
        raise ToolError("Kesit en az 2 nokta ister.")
    env0 = dict(funcs or {})
    for nm in [*(lines or {}), *(vars or {})]:
        _check_name(nm)
        if nm in RESERVED:
            raise ToolError(f"'{nm}' ayrılmış bir ad; başka ad seçin.", hint=f"Ayrılmış: {sorted(RESERVED)}")
    if twice := set(lines or {}) & set(vars or {}):
        raise ToolError(f"Hem lines hem vars içinde: {sorted(twice)}")
    env0.update({nm: interpolator(p, nm) for nm, p in (lines or {}).items()})
    bad = [g for g in guides or [] if not 0 <= g < len(points)]
    if bad:
        raise ToolError(f"guides nokta indeksleri 0–{len(points) - 1} arasında olmalı: {bad}")
    out: dict[str, list] = {}
    rails: dict[int, list] = {g: [] for g in guides or []}
    for i in range(stations):
        t = i / (stations - 1)
        if spacing == "cosine":
            t = (1 - math.cos(math.pi * t)) / 2
        x = x_from + (x_to - x_from) * t
        env = {**env0, "x": x, "t": t, "i": float(i), "n": float(stations)}
        env.update({up: env0[lo](x) for up, lo in (("H", "h"), ("W", "w"), ("B", "b")) if lo in env0})
        where = "vars"
        try:
            for nm, ex in (vars or {}).items():
                where = f"vars.{nm}"
                env[nm] = evaluate(ex, env)
            pts = []
            for k, (ey, ez) in enumerate(points):
                where = f"points[{k}]"
                pts.append([round(x, 2), round(evaluate(ey, env), 2), round(evaluate(ez, env), 2)])
        except ExprError as exc:
            known = sorted(k for k in env if k not in FUNCS)
            raise ToolError(f"{where}, x = {x:.1f}: {exc}", hint=f"Kullanılabilir adlar: {known}") from None
        for k, (p, q) in enumerate(zip(pts, pts[1:])):
            if math.dist(p, q) < 0.01:
                raise ToolError(f"x = {x:.1f}: points[{k}] ve points[{k + 1}] üst üste ({p[1:]}).", hint="Spline kurulamaz; formülü düzeltin.")
        for g in rails:
            rails[g].append(pts[g])
        out[f"{name}_k{i:02d}"] = mirrored(pts, axis=1) if full_width else pts
    out.update({f"{name}_kilavuz{g}": r for g, r in rails.items()})
    return out


@tool(
    "section_family",
    """Formülden kesit ailesi: x_from…x_to arasında her istasyonda points [[y_ifade, z_ifade]…]; curves3d.<name>_kNN olarak yazar (sonra spline_curve key 'curves3d.<name>_k*' → loft_surface). Adlar: x, t (0–1), i, n; contours'tan H üst z, W yarım genişlik, B alt z ve h(x) w(x) b(x), wb, rf, rr; lines {ad: [[x,v]…]} → ad(x); vars {ad: ifade} sırayla. Fonksiyonlar: min max abs sqrt sin cos tan atan2 exp log radians degrees smoothstep(e0,e1,v) lerp(a,b,t) clamp(v,lo,hi) pi. guides: nokta indeksleri → <name>_kilavuz<i>.""",
    {"properties": {"name": {"type": "string"}, "x_from": NUM, "x_to": NUM, "stations": {"type": "integer", "minimum": 2, "maximum": 60},
                    "points": {"type": "array", "minItems": 2, "maxItems": 40, "items": {
                        "type": "array", "items": {"type": ["string", "number"]}, "minItems": 2, "maxItems": 2}},
                    "spacing": {"enum": ["uniform", "cosine"]}, "contours": {"type": "string"},
                    "lines": {"type": "object", "additionalProperties": PTS2},
                    "vars": {"type": "object", "additionalProperties": {"type": ["string", "number"]}},
                    "full_width": {"type": "boolean", "description": "y ≥ 0 yarısını −y…+y yap"},
                    "guides": {"type": "array", "items": {"type": "integer"}}, "file": {"type": "string"}},
     "required": ["name", "x_from", "x_to", "stations", "points"]},
    mutating=False, category="blueprint", needs_catia=False,
)
def section_family(s, name, x_from, x_to, stations, points, spacing="uniform", contours=None, lines=None, vars=None,  # noqa: A002
                   full_width=False, guides=None, file=DEFAULT_CURVES):
    funcs = contour_functions(_read_json(s.resolve_path(contours, must_exist=True))) if contours else {}
    curves = build_sections(name, x_from, x_to, stations, points, spacing, funcs, lines, vars, full_width, guides)
    path = _merge_curves(s, file, curves, replace_prefix=name)
    keys = [k for k in curves if "_kilavuz" not in k]
    ys = [p[1] for k in keys for p in curves[k]]
    zs = [p[2] for k in keys for p in curves[k]]
    return {"file": _rel(s, path), "sections": f"curves3d.{name}_k*", "count": len(keys), "points_per_section": len(curves[keys[0]]),
            "guides": [f"curves3d.{k}" for k in curves if "_kilavuz" in k], "y_range": [min(ys), max(ys)], "z_range": [min(zs), max(zs)],
            "first": curves[keys[0]], "middle": curves[keys[len(keys) // 2]], "last": curves[keys[-1]]}
