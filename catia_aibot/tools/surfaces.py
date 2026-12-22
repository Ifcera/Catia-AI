"""Generative Shape Design (GSD) tel kafes araçları: 3D spline, çember, iki görünüşten 3D eğri (combine).

Araç gövdesi gibi serbest biçimli yüzeylerin iskeleti için. Uzun nokta listeleri modelin bağlamına girmesin diye
spline noktaları çalışma klasöründeki bir JSON dosyasından da okunabilir (source = {file, key}).

R20'de doğrulananlar (docs/R20_API_NOTLARI.md, "GSD yüzeyleri"): AddNewSpline + SetSplineType(0) + AddPoint,
AddNewCircleCtrRad, AddNewCombine.
"""
from __future__ import annotations

import fnmatch
import json

import pywintypes

from ..catia.errors import ToolError, com_error_text
from ..catia.session import CatiaSession, r3
from .registry import DOC_PROP, VEC3, tool

AXIS_PLANE = {"X": "PlaneYZ", "Y": "PlaneZX", "Z": "PlaneXY"}  # eksene dik ana düzlem (normali o eksen)
AXIS_INDEX = {"X": 0, "Y": 1, "Z": 2}


class _Wire:
    """Tel kafes işlemi: belge, parça, geometrik set; oluşturulanları geri alma günlüğüne yazar."""

    def __init__(self, s: CatiaSession, document, set_name: str):
        self.s = s
        self.doc, self.part = s.part_document(document)
        self.hsf = self.part.HybridShapeFactory
        self.set = self._gset(self.part.HybridBodies, set_name or "Wireframe")

    def _gset(self, coll, name):
        try:
            return coll.Item(name)
        except pywintypes.com_error:
            hb = coll.Add()
            hb.Name = name
            self.s.journal.record(f"{name} setini sil", lambda d=self.doc, o=hb: self.s.delete_objects(d, [o]))
            return hb

    def sub(self, name):
        return self._gset(self.set.HybridBodies, name)

    def add(self, obj, hb=None, name=None):
        (hb or self.set).AppendHybridShape(obj)
        if name:
            try:
                obj.Name = name
            except pywintypes.com_error:
                pass
        self.s.journal.record(f"{obj.Name} sil", lambda d=self.doc, o=obj: self.s.delete_objects(d, [o]))
        self.s.mark_created(self.doc, obj)
        try:
            self.part.UpdateObject(obj)
        except pywintypes.com_error as exc:
            raise ToolError(f"{obj.Name} oluşturulamadı: {com_error_text(exc)}") from None
        return obj

    def ref(self, obj):
        return self.s.ref(self.part, obj)

    def length(self, obj) -> float:
        return float(self.s.spa(self.doc).GetMeasurable(self.ref(obj)).Length)  # R20: mm


def _hide(doc, objs):
    sel = doc.Selection
    try:
        sel.Clear()
        for o in objs:
            sel.Add(o)
        if sel.Count:
            sel.VisProperties.SetShow(1)
    except pywintypes.com_error:
        pass
    finally:
        sel.Clear()


def _load_points(s: CatiaSession, source: dict) -> list | dict:
    """Nokta listesi; anahtarın son parçasında * varsa {ad: nokta listesi}."""
    path = s.resolve_path(source["file"], must_exist=True)
    data = json.loads(path.read_text(encoding="utf-8"))
    node = data
    *parents, last = str(source["key"]).split(".")
    for part in [*parents, last]:
        if "*" in part and part is last and isinstance(node, dict):
            found = {k: node[k] for k in sorted(node) if fnmatch.fnmatchcase(k, part)}
            if not found:
                raise ToolError(f"'{source['key']}' desenine uyan eğri {path.name} içinde yok.",
                                hint="Mevcut anahtarlar: " + ", ".join(list(node)[:30]))
            return found
        if not isinstance(node, dict) or part not in node:
            raise ToolError(f"'{source['key']}' anahtarı {path.name} içinde yok.",
                            hint="Mevcut anahtarlar: " + ", ".join(list(node)[:30]) if isinstance(node, dict) else None)
        node = node[part]
    return node


@tool(
    "spline_curve",
    """Noktalardan geçen 3D spline (GSD, geometrik sette). points [[x,y,z],…] ya da uzun listeler için
source {file: çalışma klasöründe JSON, key: 'a.b'}; key 'a.kaput_k*' uyan tüm eğrileri tek çağrıda kurar (ad = anahtar, name = önek); offset [dx,dy,dz], mirror_y (y → −y). closed. Noktalar gizli alt sete konur.""",
    {"properties": {"document": DOC_PROP, "points": {"type": "array", "items": VEC3},
                    "source": {"type": "object", "properties": {"file": {"type": "string"}, "key": {"type": "string"}},
                               "required": ["file", "key"]},
                    "offset": VEC3, "mirror_y": {"type": "boolean"}, "closed": {"type": "boolean"},
                    "name": {"type": "string"}, "set": {"type": "string"}}},
    category="surface",
)
def spline_curve(s, document=None, points=None, source=None, offset=None, mirror_y=False, closed=False, name=None,
                 set=None):  # noqa: A002 - şema adı
    pts = points if points is not None else (_load_points(s, source) if source else None)
    if not pts:
        raise ToolError("points ya da source verin.")
    if isinstance(pts, dict):
        many = {f"{name or ''}{k}{'_ayna' if mirror_y else ''}": _prepare(v, offset, mirror_y) for k, v in pts.items()}
        w = _Wire(s, document, set)
        made = [_spline(w, v, closed, k) for k, v in many.items()]
        _hide(w.doc, [w.sub(f"{w.set.Name}_noktalar")])
        return {"curves": [sp.Name for sp in made], "count": len(made), "set": w.set.Name}
    pts = _prepare(pts, offset, mirror_y)
    w = _Wire(s, document, set)
    sp = _spline(w, pts, closed, name)
    _hide(w.doc, [w.sub(f"{w.set.Name}_noktalar")])
    return {"curve": sp.Name, "set": w.set.Name, "points": len(pts), "length_mm": r3(w.length(sp)),
            "start": [r3(c) for c in pts[0]], "end": [r3(c) for c in pts[-1]]}


def _prepare(pts, offset, mirror_y) -> list:
    pts = [[float(c) for c in p] for p in pts]
    if any(len(p) != 3 for p in pts):
        raise ToolError("Her nokta [x, y, z] olmalı.")
    if len(pts) < 2:
        raise ToolError("En az 2 nokta gerekli.")
    if mirror_y:
        pts = [[p[0], -p[1], p[2]] for p in pts]
    if offset:
        pts = [[p[i] + float(offset[i]) for i in range(3)] for p in pts]
    return pts


def _spline(w: _Wire, pts, closed: bool, name: str | None):
    psub = w.sub(f"{w.set.Name}_noktalar")
    sp = w.hsf.AddNewSpline()
    sp.SetSplineType(0)
    sp.SetClosing(1 if closed else 0)
    for p in pts:
        sp.AddPoint(w.ref(w.add(w.hsf.AddNewPointCoord(*p), psub)))
    return w.add(sp, name=name)


@tool(
    "circle_curve",
    """Merkez + yarıçapla çember (GSD): axis = çember düzleminin normali ('X'|'Y'|'Z'); ör. yandan görünen teker için 'Y'.""",
    {"properties": {"document": DOC_PROP, "center": VEC3, "radius": {"type": "number"},
                    "axis": {"enum": ["X", "Y", "Z"]}, "name": {"type": "string"}, "set": {"type": "string"}},
     "required": ["center", "radius"]},
    category="surface",
)
def circle_curve(s, center, radius, document=None, axis="Y", name=None, set=None):  # noqa: A002
    if radius <= 0:
        raise ToolError("radius pozitif olmalı.")
    w = _Wire(s, document, set)
    base = getattr(w.part.OriginElements, AXIS_PLANE[axis])
    pl = w.add(w.hsf.AddNewPlaneOffset(w.ref(base), float(center[AXIS_INDEX[axis]]), False), w.sub(f"{w.set.Name}_destek"))
    c = w.add(w.hsf.AddNewPointCoord(*map(float, center)), w.sub(f"{w.set.Name}_noktalar"))
    circ = w.add(w.hsf.AddNewCircleCtrRad(w.ref(c), w.ref(pl), False, float(radius)), name=name)
    _hide(w.doc, [w.sub(f"{w.set.Name}_destek"), w.sub(f"{w.set.Name}_noktalar")])
    return {"curve": circ.Name, "set": w.set.Name, "length_mm": r3(w.length(circ))}


@tool(
    "combine_curves",
    """İki görünüşteki düzlemsel eğriden 3D eğri (GSD Combine): her eğri kendi düzleminin normali boyunca uzatılır,
kesişimi alınır. Ör. yandan (y=0 düzleminde) çizgi + üstten (z=0 düzleminde) çizgi → 3D omuz çizgisi.""",
    {"properties": {"document": DOC_PROP, "a": {"type": "string"}, "b": {"type": "string"},
                    "name": {"type": "string"}, "set": {"type": "string"}},
     "required": ["a", "b"]},
    category="surface",
)
def combine_curves(s, a, b, document=None, name=None, set=None):  # noqa: A002
    w = _Wire(s, document, set)
    ca, cb = s.find_object(w.part, a), s.find_object(w.part, b)
    cmb = w.hsf.AddNewCombine(w.ref(ca), w.ref(cb), 1)
    w.add(cmb, name=name)
    return {"curve": cmb.Name, "set": w.set.Name, "length_mm": r3(w.length(cmb))}


def _area(w: _Wire, obj) -> float:
    return float(w.s.spa(w.doc).GetMeasurable(w.ref(obj)).Area) * 1e6  # R20: m² -> mm²


@tool(
    "loft_surface",
    """Kesit eğrilerinden çok kesitli yüzey (GSD Multi-sections Surface): sections sırayla (aynı yönde çizilmiş),
guides isteğe bağlı kılavuz eğriler (her kesiti kesmeli). Kesit adları desen olabilir: 'sec_*', 'k[0-9][0-9]' (ada göre sıralanır).""",
    {"properties": {"document": DOC_PROP, "sections": {"type": "array", "items": {"type": "string"}},
                    "guides": {"type": "array", "items": {"type": "string"}},
                    "name": {"type": "string"}, "set": {"type": "string"}},
     "required": ["sections"]},
    category="surface",
)
def loft_surface(s, sections, document=None, guides=None, name=None, set=None):  # noqa: A002
    import fnmatch

    w = _Wire(s, document, set)

    def expand(names):
        out = []
        for n in names:
            if any(ch in n for ch in "*?["):
                found = []
                hbs = [w.part.HybridBodies.Item(i) for i in range(1, w.part.HybridBodies.Count + 1)]
                for hb in hbs:
                    for i in range(1, hb.HybridShapes.Count + 1):
                        nm = hb.HybridShapes.Item(i).Name
                        if fnmatch.fnmatchcase(nm, n):
                            found.append(nm)
                if not found:
                    raise ToolError(f"'{n}' desenine uyan eğri yok.")
                out += sorted(found)
            else:
                out.append(n)
        return out

    secs, gds = expand(sections), expand(guides or [])
    if len(secs) < 2:
        raise ToolError("En az 2 kesit gerekli.")
    lf = w.hsf.AddNewLoft()
    lf.SectionCoupling = 1  # oran
    lf.Relimitation = 1
    lf.CanonicalDetection = 2
    for n in secs:
        lf.AddSectionToLoft(w.ref(s.find_object(w.part, n)), 1, None)
    for n in gds:
        lf.AddGuide(w.ref(s.find_object(w.part, n)))
    w.add(lf, name=name)
    return {"surface": lf.Name, "set": w.set.Name, "sections": len(secs), "guides": len(gds),
            "area_mm2": r3(_area(w, lf))}


@tool(
    "symmetry",
    """Eğri/yüzeyin simetriği (GSD): plane 'XY'|'YZ'|'ZX' ya da düzlem adı. Araçta orta düzlem 'ZX' (y → −y).""",
    {"properties": {"document": DOC_PROP, "element": {"type": "string"}, "plane": {"type": "string"},
                    "name": {"type": "string"}, "set": {"type": "string"}},
     "required": ["element"]},
    category="surface",
)
def symmetry(s, element, document=None, plane="ZX", name=None, set=None):  # noqa: A002
    w = _Wire(s, document, set)
    key = {"XY": "PlaneXY", "YZ": "PlaneYZ", "ZX": "PlaneZX", "XZ": "PlaneZX"}.get(str(plane).upper())
    pl = getattr(w.part.OriginElements, key) if key else s.find_object(w.part, plane)
    sym = w.add(w.hsf.AddNewSymmetry(w.ref(s.find_object(w.part, element)), w.ref(pl)), name=name)
    return {"element": sym.Name, "set": w.set.Name}


@tool(
    "join_surfaces",
    """Yüzeyleri/eğrileri tek elemanda birleştirir (GSD Join); tolerance = birleştirme mesafesi mm (varsayılan 0,001;
R20: ≥0,05 bazen başarısız). Bağlantısızlık hata verir; komşu loftlar ortak kılavuzla kurulursa kenarlar birebir oturur.""",
    {"properties": {"document": DOC_PROP, "elements": {"type": "array", "items": {"type": "string"}},
                    "tolerance": {"type": "number"}, "name": {"type": "string"}, "set": {"type": "string"}},
     "required": ["elements"]},
    category="surface",
)
def join_surfaces(s, elements, document=None, tolerance=0.001, name=None, set=None):  # noqa: A002
    if len(elements) < 2:
        raise ToolError("En az 2 eleman gerekli.")
    w = _Wire(s, document, set)
    objs = [s.find_object(w.part, n) for n in elements]
    j = w.hsf.AddNewJoin(w.ref(objs[0]), w.ref(objs[1]))
    for o in objs[2:]:
        j.AddElement(w.ref(o))
    for meth, val in (("SetConnex", 1), ("SetDeviation", float(tolerance))):  # SetDeviation = birleştirme mesafesi
        try:  # R20: SetDistance/SetTolerance yok; birleştirme mesafesi SetDeviation (varsayılan 0,001 mm)
            getattr(j, meth)(val)
        except (pywintypes.com_error, AttributeError):
            pass
    w.add(j, name=name)
    out = {"element": j.Name, "set": w.set.Name}
    try:
        out["area_mm2"] = r3(_area(w, j))
    except pywintypes.com_error:
        pass
    return out


@tool(
    "fill_surface",
    """Kapalı sınırı dolduran yüzey (GSD Fill): boundaries uç uca kapalı bir halka oluşturan eğriler (sırayla).
Ör. araç burnu: kesit + simetriği + alt kenar çizgisi.""",
    {"properties": {"document": DOC_PROP, "boundaries": {"type": "array", "items": {"type": "string"}},
                    "name": {"type": "string"}, "set": {"type": "string"}},
     "required": ["boundaries"]},
    category="surface",
)
def fill_surface(s, boundaries, document=None, name=None, set=None):  # noqa: A002
    if len(boundaries) < 2:
        raise ToolError("En az 2 sınır eğrisi gerekli.")
    w = _Wire(s, document, set)
    f = w.hsf.AddNewFill()
    for n in boundaries:
        f.AddBound(w.ref(s.find_object(w.part, n)))
    f.Continuity = 0
    w.add(f, name=name)
    return {"surface": f.Name, "set": w.set.Name, "area_mm2": r3(_area(w, f))}


def _direction(w: _Wire, direction):
    if isinstance(direction, str):
        a = direction.strip().upper()
        sign = -1.0 if a.startswith("-") else 1.0
        v = [0.0, 0.0, 0.0]
        v[AXIS_INDEX[a.lstrip("+-")]] = sign
    else:
        v = [float(c) for c in direction]
    return w.hsf.AddNewDirectionByCoord(*v)


@tool(
    "extrude_surface",
    """Eğriyi doğrultu boyunca uzatarak yüzey (GSD Extrude): direction 'X'|'-Y'… ya da vektör; length (ileri),
length2 (geri, varsayılan 0). Ör. teker davlumbazı kesicisi: çember, 'Y', length = length2 = 1300.""",
    {"properties": {"document": DOC_PROP, "profile": {"type": "string"},
                    "direction": {"anyOf": [{"type": "string"}, VEC3]}, "length": {"type": "number"},
                    "length2": {"type": "number"}, "name": {"type": "string"}, "set": {"type": "string"}},
     "required": ["profile", "direction", "length"]},
    category="surface",
)
def extrude_surface(s, profile, direction, length, document=None, length2=0.0, name=None, set=None):  # noqa: A002
    w = _Wire(s, document, set)
    ex = w.hsf.AddNewExtrude(w.ref(s.find_object(w.part, profile)), float(length), float(length2 or 0.0),
                             _direction(w, direction))
    w.add(ex, name=name)
    return {"surface": ex.Name, "set": w.set.Name, "area_mm2": r3(_area(w, ex))}


@tool(
    "split_surface",
    """Yüzeyi/eğriyi bir kesiciyle (yüzey ya da düzlem) böler ve bir tarafı tutar (GSD Split). keep: 'larger' (varsayılan;
ör. gövdeden davlumbaz deliği açarken gövde kalır) | 'smaller' | 'side1' | 'side2'. Kaldırılan kısım sonuçta görünmez.""",
    {"properties": {"document": DOC_PROP, "element": {"type": "string"}, "cutter": {"type": "string"},
                    "keep": {"enum": ["larger", "smaller", "side1", "side2"]},
                    "name": {"type": "string"}, "set": {"type": "string"}},
     "required": ["element", "cutter"]},
    category="surface",
)
def split_surface(s, element, cutter, document=None, keep="larger", name=None, set=None):  # noqa: A002
    w = _Wire(s, document, set)
    el, ct = s.find_object(w.part, element), s.find_object(w.part, cutter)
    total = _area(w, el)

    def make(orient):
        sp = w.hsf.AddNewHybridSplit(w.ref(el), w.ref(ct), orient)
        w.add(sp)
        return sp

    orient = -1 if keep == "side2" else 1
    sp = make(orient)
    area = _area(w, sp)
    if area >= total - 1e-3:
        raise ToolError(f"{cutter} {element} elemanını bölmedi (alan değişmedi).",
                        hint="Kesici elemanı tamamen kesmeli; konumunu/uzunluğunu kontrol edin.")
    if (keep == "larger" and area < total / 2) or (keep == "smaller" and area > total / 2):
        s.delete_objects(w.doc, [sp])
        sp = make(-orient)
        area = _area(w, sp)
    if name:
        sp.Name = name
    _hide(w.doc, [el])
    return {"element": sp.Name, "set": w.set.Name, "area_mm2": r3(area), "removed_mm2": r3(total - area)}


@tool(
    "set_appearance",
    """Nesnelerin görünümü: color [r,g,b] (0–255), opacity 0–1 (0 = tam saydam, ör. cam 0,3). Yüzey, gövde ya da set adı.
Yalnız görüntü özelliğidir (geometri değişmez); geri alınabilir.""",
    {"properties": {"document": DOC_PROP, "elements": {"type": "array", "items": {"type": "string"}},
                    "color": {"type": "array", "items": {"type": "integer"}, "minItems": 3, "maxItems": 3},
                    "opacity": {"type": "number"}},
     "required": ["elements"]},
    category="surface",
)
def set_appearance(s, elements, document=None, color=None, opacity=None):
    if color is None and opacity is None:
        raise ToolError("color ya da opacity verin.")
    doc, part = s.part_document(document)

    def find(n):
        try:
            return part.HybridBodies.Item(n)
        except pywintypes.com_error:
            pass
        try:
            return part.Bodies.Item(n)
        except pywintypes.com_error:
            return s.find_object(part, n)

    objs = [find(n) for n in elements]
    sel = doc.Selection

    def apply(o, col, op):
        sel.Clear()
        sel.Add(o)
        vp = sel.VisProperties
        if col is not None:
            vp.SetRealColor(int(col[0]), int(col[1]), int(col[2]), 1)
        if op is not None:
            vp.SetRealOpacity(int(op), 1)
        sel.Clear()

    def current(o):
        sel.Clear()
        sel.Add(o)
        try:
            col = list(s.vb_outs(sel.VisProperties, "GetRealColor", 3))
        except Exception:  # noqa: BLE001
            col = None
        try:
            op = int(s.vb_outs(sel.VisProperties, "GetRealOpacity", 1)[0])
        except Exception:  # noqa: BLE001
            op = None
        sel.Clear()
        return col, op

    op255 = None if opacity is None else max(0, min(255, round(float(opacity) * 255)))
    for o in objs:
        old = current(o)
        apply(o, color, op255)
        s.journal.record(f"{o.Name} görünümünü geri al",
                         lambda o=o, old=old: apply(o, old[0], old[1]) if old != (None, None) else None)
    return {"elements": [o.Name for o in objs], "color": color, "opacity": opacity}
