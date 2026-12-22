"""Teknik resim: parçadan ölçülü CATDrawing + PDF.

Görünüşler parçaya bağlıdır (parça değişince CATIA'da "Update" ile yenilenir). Ölçüler İncele ile aynı analizden gelir ve
görünüşün üzerine normal CATIA ölçüsü olarak konur; bunlar parçaya bağlı DEĞİLDİR, parça değişirse resim yeniden üretilmelidir.

R20'de doğrulananlar:
- Her görünüş DefineFrontView(sağ, yukarı) ile kendi yönünde kurulur. DefineProjectionView boş görünüş verdi.
- Görünüşün 2B koordinatı = parça koordinatının (sağ, yukarı) izdüşümü; v.x, v.y ise kâğıtta parçanın ORTASININ yeri.
- Dimensions.Add(0, …, 1|2): 1 yatay, 2 dikey ölçü; Add(9, …) çap. Görünüş önce Activate edilmeli.
- PaperSize: 3 = A1, 4 = A2, 5 = A3, 6 = A4.
Yerleşim ISO-E (birinci açı): üst görünüş ön görünüşün altında, soldan görünüş sağında.
"""
from __future__ import annotations

import math
import time

import pywintypes

from ..catia import inspection
from ..catia.errors import ToolError, com_error_text
from ..catia.session import CatiaSession, dot, r3
from ..i18n import t
from .registry import BODY_PROP, DOC_PROP, tool

SHEETS = {"A4": (6, 297.0, 210.0), "A3": (5, 420.0, 297.0), "A2": (4, 594.0, 420.0), "A1": (3, 841.0, 594.0)}
SCALES = [10, 5, 2, 1, 0.5, 0.2, 0.1, 0.05, 0.02, 0.01]
# görünüş -> (ad, sağ, yukarı, bu görünüşte dolu görünen yüzeylerin normali)
VIEWS = {"front": ("Ön görünüş", (1, 0, 0), (0, 0, 1)), "top": ("Üst görünüş", (1, 0, 0), (0, 1, 0)),
         "left": ("Soldan görünüş", (0, -1, 0), (0, 0, 1))}
MAX_SIDE = 5        # bir kenara en fazla bu kadar ara ölçü
MAX_HOLE_DIMS = 6   # bir görünüşte en fazla bu kadar deliğin yeri ölçülür (hepsi tabloda)
STEP = 8.0          # ölçü çizgileri arası (kâğıt mm)

_VB = """Public Function f(v, dims, circles, texts, segs, clean)
 On Error Resume Next
 Dim fac, i, e(1), e1(0), p(3), p1(1), d, tx, n, ln
 v.Activate
 If clean Then
  Do While v.Texts.Count > 0
   v.Texts.Remove 1
  Loop
 End If
 Set fac = v.Factory2D
 n = 0
 For i = 0 To (UBound(dims) + 1) / 7 - 1
  p(0) = dims(7 * i) : p(1) = dims(7 * i + 1) : p(2) = dims(7 * i + 2) : p(3) = dims(7 * i + 3)
  Set e(0) = fac.CreatePoint(p(0), p(1)) : Set e(1) = fac.CreatePoint(p(2), p(3))
  Err.Clear
  Set d = v.Dimensions.Add(0, e, p, CLng(dims(7 * i + 4)))
  If Err.Number = 0 Then n = n + 1 : d.MoveValue dims(7 * i + 5), dims(7 * i + 6), 0, 0
 Next
 For i = 0 To (UBound(circles) + 1) / 3 - 1
  Set e1(0) = fac.CreateClosedCircle(circles(3 * i), circles(3 * i + 1), circles(3 * i + 2))
  p1(0) = circles(3 * i) + circles(3 * i + 2) * 0.7071 : p1(1) = circles(3 * i + 1) + circles(3 * i + 2) * 0.7071
  Err.Clear
  Set d = v.Dimensions.Add(9, e1, p1, 0)
  If Err.Number = 0 Then n = n + 1
 Next
 For i = 0 To (UBound(segs) + 1) / 4 - 1
  Set ln = fac.CreateLine(segs(4 * i), segs(4 * i + 1), segs(4 * i + 2), segs(4 * i + 3))
 Next
 For i = 0 To (UBound(texts) + 1) / 4 - 1
  Set tx = v.Texts.Add(texts(4 * i), texts(4 * i + 1), texts(4 * i + 2))
  tx.SetFontSize 0, 0, texts(4 * i + 3)
 Next
 f = n
End Function
"""
_VB_MATERIAL = """Public Function f(m, b)
 Dim x
 Set x = Nothing
 m.GetMaterialOnBody b, x
 Set f = x
End Function
"""


def material_of(s: CatiaSession, part, body):
    """Gövdeye atanmış malzeme (COM nesnesi) ya da None."""
    try:
        mgr = part.GetItem("CATMatManagerVBExt")
        return s.app.SystemService.Evaluate(_VB_MATERIAL, 0, "f", [mgr, body])
    except pywintypes.com_error:
        return None


# =================================================================== yerleşim (CATIA gerekmez)
def layout(size, sheet: str | None = None, stacks: dict | None = None) -> dict:
    """Parça boyutu ve görünüşlerin kenarlarındaki ölçü sayısına göre kâğıt, ölçek ve görünüş merkezleri."""
    X, Y, Z = size
    st = {v: {"above": 0, "below": 0, "left": 0, "right": 0, **((stacks or {}).get(v) or {})} for v in VIEWS}

    def pad(n):
        return 8 + STEP * n if n else 4

    left = max(pad(st["front"]["left"]), pad(st["top"]["left"])) + 12
    top = max(pad(st["front"]["above"]), pad(st["left"]["above"])) + 10
    mid_v = pad(st["front"]["below"]) + pad(st["top"]["above"]) + 4
    mid_h = pad(max(st["front"]["right"], st["top"]["right"])) + pad(st["left"]["left"]) + 8
    after = pad(st["left"]["right"]) + 10
    iso_w, iso_h = (X + Y) * 0.708, Z * 0.817 + (X + Y) * 0.409

    def fits(w, h, k):
        return (left + X * k + mid_h + Y * k + after + iso_w * k + 14 <= w
                and top + Z * k + mid_v + Y * k + pad(st["top"]["below"]) + 10 <= h and 14 + iso_h * k + 66 <= h
                and left + X * k + pad(st["top"]["right"]) + 130 <= w)

    names = [sheet] if sheet else list(SHEETS)
    # önce en az 1:1, olmazsa 1:2, 1:5…; her adımda en küçük yeterli kâğıt
    name, k = next(((n, k) for need in (1, 0.5, 0.2, 0) for n in names for k in SCALES
                    if k >= need and fits(*SHEETS[n][1:], k)), (names[-1], SCALES[-1]))
    _, w, h = SHEETS[name]
    fx, fy = left + X * k / 2, h - top - Z * k / 2
    return {"sheet": name, "width": w, "height": h, "scale": k,
            "front": (fx, fy), "top": (fx, fy - Z * k / 2 - mid_v - Y * k / 2), "left": (left + X * k + mid_h + Y * k / 2, fy),
            "iso": (w - 14 - iso_w * k / 2, h - 14 - iso_h * k / 2), "table_x": left + X * k + pad(st["top"]["right"]) + 6}


def scale_text(k: float) -> str:
    return f"{k:g}:1" if k >= 1 else f"1:{1 / k:g}"


def view_dims(a: dict, view: str, k: float) -> dict:
    """Bir görünüşün ölçüleri: [(x1,y1,x2,y2, 1 yatay|2 dikey, yazı x, yazı y)], çaplar ve delik etiketleri."""
    _, right, up = VIEWS[view]
    lo, hi = a["bbox"]["min"], a["bbox"]["max"]
    corners = [(x, y, z) for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])]
    us, vs = [dot(c, right) for c in corners], [dot(c, up) for c in corners]
    u0, u1, v0, v1 = min(us), max(us), min(vs), max(vs)
    gap = STEP / k
    dims, circles, labels, below, side = [], [], [], [], []
    # hangi eksen hangi görünüşte ölçülür (her ölçü bir kez): X ve Z önde, Y üstte
    show_h, show_v = view in ("front",), view in ("front", "top")
    for d in a["linear"]:
        pa, pb = d["a"], d["b"]
        ua, ub, va, vb = dot(pa, right), dot(pb, right), dot(pa, up), dot(pb, up)
        if abs(va - vb) < 0.01 and abs(ua - ub) > 0.01 and abs(abs(ua - ub) - d["length"]) < 0.01 and show_h:
            below.append((min(ua, ub), max(ua, ub)))
        elif abs(ua - ub) < 0.01 and abs(va - vb) > 0.01 and abs(abs(va - vb) - d["length"]) < 0.01 and show_v:
            side.append((min(va, vb), max(va, vb)))
    below, side = sorted(set(below), key=lambda i: i[1] - i[0])[-MAX_SIDE:], sorted(set(side), key=lambda i: i[1] - i[0])[-MAX_SIDE:]
    for i, (p, q) in enumerate(below, start=1):
        dims.append((p, v0, q, v0, 1, (p + q) / 2, v0 - i * gap))
    if show_h:
        dims.append((u0, v0, u1, v0, 1, (u0 + u1) / 2, v0 - (len(below) + 1) * gap))
    for i, (p, q) in enumerate(side, start=1):
        dims.append((u0, p, u0, q, 2, u0 - i * gap, (p + q) / 2))
    if show_v:
        dims.append((u0, v0, u0, v1, 2, u0 - (len(side) + 1) * gap, (v0 + v1) / 2))
    # bu görünüşe dik delikler
    n = [right[1] * up[2] - right[2] * up[1], right[2] * up[0] - right[0] * up[2], right[0] * up[1] - right[1] * up[0]]
    seen, cols, rows = set(), [], []
    for i, h in enumerate(a["holes"], start=1):
        fr = a["frames"].get(h.get("on_face"))
        if not fr or not (dot(fr["normal"], n) > 0.999 or h.get("through") and dot(fr["normal"], n) < -0.999):
            continue
        u, v = dot(h["center"], right), dot(h["center"], up)
        r = h["diameter"] / 2
        labels.append((f"D{i}", u + r * 0.8, v + r * 0.8 + 4 / k))
        if (round(h["diameter"], 2)) not in seen:
            seen.add(round(h["diameter"], 2))
            circles.append((u, v, r))
        # aynı hizadaki deliklerin yeri bir kez ölçülür
        if all(abs(u - c[0]) > 0.01 for c in cols) and len(cols) < MAX_HOLE_DIMS:
            cols.append((u, v))
        if all(abs(v - c[1]) > 0.01 for c in rows) and len(rows) < MAX_HOLE_DIMS:
            rows.append((u, v))
    # yatay yer üstten, dikey yer sağdan ölçülendirilir (dış ölçülere karışmasın); kısa olan içte
    for i, (u, v) in enumerate(sorted(cols), start=1):
        dims.append((u0, v, u, v, 1, (u0 + u) / 2, v1 + i * gap))
    for i, (u, v) in enumerate(sorted(rows, key=lambda c: c[1]), start=1):
        dims.append((u, v0, u, v, 2, u1 + i * gap, (v0 + v) / 2))
    return {"dims": dims, "circles": circles, "labels": labels,
            "stacks": {"above": len(cols), "right": len(rows), "below": len(below) + bool(show_h), "left": len(side) + bool(show_v)}}


def hole_table(a: dict) -> list[str]:
    rows = []
    for i, h in enumerate(a["holes"], start=1):
        depth = t("boydan boya") if h.get("through") else t("derinlik {d}").format(d=f"{r3(h['depth']):g}") if h.get("depth") else ""
        rows.append(f"D{i}: Ø{r3(h['diameter']):g} {depth}")
    return rows


# =================================================================== araç
@tool(
    "create_drawing",
    """Parçadan ölçülü teknik resim: ön, üst, soldan ve izometrik görünüş, dış ölçüler, delik çap/yerleri, delik tablosu, antet; CATDrawing + PDF olarak çalışma klasörüne kaydeder. sheet: A4|A3|A2|A1 (boşsa otomatik).""",
    {"properties": {"document": DOC_PROP, "body": BODY_PROP, "sheet": {"enum": list(SHEETS)}, "filename": {"type": "string"}}},
    category="drawing",
)
def create_drawing(s: CatiaSession, document=None, body=None, sheet=None, filename=None):
    from .document import _backup_other, _close_quietly

    pdoc, part = s.part_document(document)
    b = s.body(part, body)
    a = inspection.analyze(s, pdoc, part, b)
    pn = pdoc.Product.PartNumber
    size = a["bbox"]["size"]
    lay = layout(size, sheet, {v: view_dims(a, v, 1.0)["stacks"] for v in VIEWS})
    k = lay["scale"]
    mat = material_of(s, part, b)
    dd = s.app.Documents.Add("Drawing")
    s.journal.record(f"{dd.Name} belgesini kapat", lambda d=dd: _close_quietly(d))
    s.own_docs.add(dd.Name)
    ev = s.app.SystemService.Evaluate
    try:
        dd.Standard = 1  # ISO
        sh = dd.Sheets.ActiveSheet
        sh.PaperSize, sh.Orientation = SHEETS[lay["sheet"]][0], 1  # yatay
        total = 0
        for key, (title, right, up) in VIEWS.items():
            v = sh.Views.Add(t(title))
            v.x, v.y, v.Scale = *lay[key], k
            g = v.GenerativeBehavior
            g.Document = pdoc
            g.DefineFrontView(*right, *up)
            g.Update()
            vd = view_dims(a, key, k)
            marks = [c for u, w, r in vd["circles"] for c in (u - 1.3 * r, w, u + 1.3 * r, w, u, w - 1.3 * r, u, w + 1.3 * r)]
            total += int(ev(_VB, 0, "f", [v, [float(x) for d in vd["dims"] for x in d], [float(x) for c in vd["circles"] for x in c],
                                         [x for tx, u, w in vd["labels"] for x in (tx, u, w, 3.5)], marks, True]))
        v = sh.Views.Add(t("İzometrik"))
        v.x, v.y, v.Scale = *lay["iso"], k
        g = v.GenerativeBehavior
        g.Document = pdoc
        g.DefineIsometricView(-0.70711, 0.70711, 0.0, -0.40825, -0.40825, 0.81650)
        g.Update()
        ev(_VB, 0, "f", [v, [], [], [], [], True])  # yalnız otomatik "Scale: 1:1" yazısını sil
        _title_block(s, sh, lay, [
            (t("Parça"), pn), (t("Malzeme"), mat.Name if mat is not None else "—"), (t("Ölçek"), scale_text(k)),
            (t("Boyut"), " × ".join(f"{r3(x):g}" for x in size)), (t("Birim"), "mm  ·  ISO-E"), (t("Tarih"), time.strftime("%d.%m.%Y"))],
            hole_table(a))
        sh.Views.Item(1).Activate()
        dd.Update()
    except pywintypes.com_error as exc:
        raise ToolError(f"Teknik resim oluşturulamadı: {com_error_text(exc)}", hint="Drafting lisansı olmayabilir.") from None
    p = s.resolve_path(filename or pn, suffixes=())
    p = p.with_name(p.stem + ".CATDrawing") if p.suffix.lower() != ".catdrawing" else p
    backup = _backup_other(s, dd, p)
    old = dd.Name
    pdf = p.with_suffix(".pdf")
    try:
        dd.SaveAs(str(p))
        dd.ExportData(str(pdf), "pdf")
    except pywintypes.com_error as exc:
        raise ToolError(f"Teknik resim kaydedilemedi: {com_error_text(exc)}", hint="PDF başka bir programda açık olabilir.") from None
    s.rename_document(old, dd.Name)
    out = {"document": dd.Name, "path": str(p), "pdf": str(pdf), "sheet": lay["sheet"], "scale": scale_text(k),
           "dimensions": total, "holes": len(a["holes"]),
           "note": "Ölçüler parçaya bağlı değildir; parça değişirse create_drawing'i yeniden çağırın."}
    if backup:
        out["backup_of_previous_file"] = str(backup)
    return out


def _title_block(s: CatiaSession, sh, lay: dict, rows: list[tuple[str, str]], holes: list[str]) -> None:
    """Çerçeve, antet ve delik tablosu — arka plan görünüşüne (kâğıt koordinatı)."""
    w, h, m = lay["width"], lay["height"], 7.0
    bw, rh = 120.0, 8.0
    x0, y0 = w - m - bw, m
    H = rh * len(rows)
    segs = [(m, m, w - m, m), (w - m, m, w - m, h - m), (w - m, h - m, m, h - m), (m, h - m, m, m),
            (x0, y0, x0, y0 + H), (x0, y0 + H, w - m, y0 + H), (x0 + 32, y0, x0 + 32, y0 + H)]
    segs += [(x0, y0 + rh * i, w - m, y0 + rh * i) for i in range(1, len(rows))]
    texts = []
    for i, (name, value) in enumerate(reversed(rows)):
        texts += [name, x0 + 2, y0 + rh * i + 5.8, 3.0, value, x0 + 35, y0 + rh * i + 6.0, 3.5]
    if holes:
        tx, top = max(lay["table_x"], m + 5), m + 8 + 5.0 * min(len(holes), 9)
        cols = max(1, int((x0 - tx) // 48))
        texts += [t("Delikler"), tx, top + 6, 3.5]
        for i, row in enumerate(holes[:9 * cols]):
            texts += [row, tx + 48 * (i // 9), top - 5.0 * (i % 9), 3.0]
    bg = sh.Views.Item(2)
    s.app.SystemService.Evaluate(_VB, 0, "f", [bg, [], [], texts, [float(c) for q in segs for c in q], False])
