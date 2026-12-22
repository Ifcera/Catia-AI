"""Gövde topolojisi: yüzeyleri ve kenarları listeleme, kalıcı kimlik verme, seçicileri çözme.

Nasıl çalışır (R20'de doğrulandı):
- Selection.Search("Topology.CGMFace,sel") / ("Topology.CGMEdge,sel") gövdenin
  o anki sonuç yüzey/kenarlarını verir. Her öğenin Reference.DisplayName'i
  "Selection_RSur:(Face:(Brp:(Pad.1;2);None:();Cf11:());Pad.1_ResultOUT;Z0;G3563)"
  biçimindedir. Sondaki "<Feature>_ResultOUT;..." kısmı ağaca feature
  eklendikçe değişir; baştaki "RSur:(Face:(...))" çekirdeği ise yüzey
  yaşadıkça aynı kalır. Bu çekirdek kalıcı anahtar olarak kullanılır.
- Anahtara oturum boyunca sabit kısa kimlik verilir (F1, F2..., E1, E2...),
  böylece asistan bir listelemeden sonraki çağrılarda aynı kimliği kullanabilir.
- Referans olarak arama sonucundaki Reference nesnesi kullanılır; CATIA
  bunu feature'a bağlarken kendi kalıcı BRep adına çevirir.
  (CreateReferenceFromBRepName ile kurulan referans R20'de ölçülemedi.)
- Kenar anahtarı iki komşu yüzeyin çekirdeğini içerir; bu sayede
  "şu iki yüzey arasındaki kenar" ya da "şu yüzeyin kenarları" seçilebilir.
- Sketch telleri (WireREdge) gövde kenarı değildir, elenir.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

import pywintypes

from .errors import ToolError
from .session import CatiaSession, cross, dot, norm, r3, vec3

AXES = {"X": (1.0, 0.0, 0.0), "Y": (0.0, 1.0, 0.0), "Z": (0.0, 0.0, 1.0)}

FACE_TYPES = {
    "PlanarFace": "planar",
    "CylindricalFace": "cylindrical",
    "ConicalFace": "conical",
    "SphericalFace": "spherical",
    "ToroidalFace": "toroidal",
}


# Seçimdeki tüm yüz/kenarları tek çağrıda ölçer (her öğe için ayrı ayrı 4–5 köprü çağrısı yerine). Okunamayan alan Empty.
_VB_MEASURE_ALL = """Public Function f(spa, sel)
 On Error Resume Next
 Dim i, m, r, out(), row(6), a(8), c(2)
 ReDim out(sel.Count - 1)
 For i = 1 To sel.Count
  Set r = sel.Item(i).Reference
  row(0) = r.DisplayName
  Set m = spa.GetMeasurable(r)
  Err.Clear : row(1) = m.GeometryName : If Err.Number <> 0 Then row(1) = 0
  Err.Clear : row(2) = m.Radius : If Err.Number <> 0 Then row(2) = Empty
  {body}
  out(i - 1) = row
 Next
 f = out
End Function
"""
_VB_EDGE = """Err.Clear : row(3) = m.Length : If Err.Number <> 0 Then row(3) = Empty
  Err.Clear : m.GetPointsOnCurve a : If Err.Number <> 0 Then row(4) = Empty Else row(4) = a
  Err.Clear : m.GetCenter c : If Err.Number <> 0 Then row(5) = Empty Else row(5) = c"""
_VB_FACE = """Err.Clear : row(3) = m.Area : If Err.Number <> 0 Then row(3) = Empty
  Err.Clear : m.GetPlane a : If Err.Number <> 0 Then row(4) = Empty Else row(4) = a
  Err.Clear : m.GetCOG c : If Err.Number <> 0 Then row(5) = Empty Else row(5) = c"""


def brep_key(display_name: str) -> str:
    s = display_name
    if s.startswith("Selection_"):
        s = s[len("Selection_"):]
    idx = s.find("_ResultOUT")
    if idx > 0:
        cut = s.rfind(";", 0, idx)
        if cut > 0:
            s = s[:cut]
    return s


def source_features(key: str) -> list[str]:
    seen: list[str] = []
    for name in re.findall(r"Brp:\(([^;()]+);", key):
        if name not in seen:
            seen.append(name)
    return seen


def face_core(face_key: str) -> str:
    # "RSur:(Face:(...))" -> "Face:(...)"  (kenar anahtarlarının içinde böyle geçer)
    if face_key.startswith("RSur:(") and face_key.endswith(")"):
        return face_key[len("RSur:("):-1]
    return face_key


def attach_circles(faces: list["Item"], edges: list["Item"]) -> None:
    """Dizi kopyalarında kenar adı kendi silindirini içermiyor: tam silindire geometriden bağlanır (yarıçap ve uç konumu)."""
    cyl = [f for f in faces if f.info.get("type") == "cylindrical" and f.info.get("radius") and f.info.get("center") and f.info.get("area_mm2")]
    ids = {f.id for f in cyl}
    for e in edges:
        i = e.info
        if i.get("type") != "circle" or not i.get("center") or ids & set(i.get("faces", [])):
            continue
        for f in cyl:
            r = f.info["radius"]
            half = f.info["area_mm2"] / (4 * math.pi * r)  # tam silindirin yarı boyu
            if abs(i["radius"] - r) < 0.01 and abs(math.dist(i["center"], f.info["center"]) - half) < 0.02:
                i["faces"] = [*i.get("faces", []), f.id]


def _through_cylinders(faces: list["Item"], edges: list["Item"], known: set[str]) -> bool:
    """Silindirin bir ucundaki düzlemin yönünden öbür ucundakini bulur (kör delik tabanı, göbek üstü).

    Uç yüzün dış sınırı bu daireyse yüz 'uç kapağı'dır. Uçlardan yalnız biri kapaksa (delik tabanı ya da göbek tepesi)
    iki normal aynı yöne bakar; ikisi de kapaksa (serbest silindir) ya da hiçbiri değilse (boydan boya delik) zıt yöne."""
    by_id = {f.id: f for f in faces}
    ends: dict[str, list] = {}
    for e in edges:
        i = e.info
        if i.get("type") != "circle" or not i.get("center"):
            continue
        fs = [by_id[x] for x in i.get("faces", []) if x in by_id]
        for c in fs:
            if c.info.get("type") == "cylindrical":
                ends.setdefault(c.id, []).extend((i["center"], i["radius"], p) for p in fs if p.info.get("normal"))

    def cap(p, c, r):
        far = 0.0
        for e in edges:
            i = e.info
            if p.id in i.get("faces", []):
                pts = [i[k] for k in ("start", "mid", "end") if i.get(k)]
                far = max([far, *(math.dist(q, c) for q in pts)])
                if i.get("type") == "circle" and i.get("center"):
                    far = max(far, math.dist(i["center"], c) + (i["radius"] if not pts else 0))
        return far <= r + 0.02

    changed = False
    for lst in ends.values():
        for ca, ra, a in lst:
            for cg, rg, g in lst:
                if a.id not in known or g.id in known or math.dist(ca, cg) < 1e-3:
                    continue
                d = norm([ca[k] - cg[k] for k in range(3)])
                sa, sg = dot(a.info["normal"], d), dot(g.info["normal"], d)
                if abs(sa) < 0.99 or abs(sg) < 0.99:
                    continue
                same = cap(a, ca, ra) != cap(g, cg, rg)
                if (sa * sg > 0) != same:
                    g.info["normal"] = vec3([-x for x in g.info["normal"]])
                g.info["normal_confidence"] = "high"
                known.add(g.id)
                changed = True
    return changed


def propagate_normals(faces: list["Item"], edges: list["Item"]) -> None:
    """Dış yönü kesin bilinen düzlemlerden, ortak doğru kenarlar üzerinden komşu düzlemlere yayılır.

    Ortak kenarda her yüzeyin 'içeri' yönü t olsun: dışbükey kenarda nF·tG < 0 ve nG·tF < 0, içbükeyde ikisi de > 0.
    Yani G'nin yönü biliniyorsa F'nin yönü, işareti aynı yapan yöndür. (Basamak, cep tabanı gibi ne en uçta ne de
    ağırlık merkezinin 'doğru' tarafında olan yüzeylerde eski tahmin ters çıkıyordu.)"""
    planar = {f.id: f for f in faces if f.info.get("normal")}
    known = {i for i, f in planar.items() if f.info.get("normal_confidence") == "high"}
    lines = [e for e in edges if e.info.get("type") == "line" and e.info.get("start") and len(set(e.info.get("faces", [])) & planar.keys()) == 2]
    outlines = {}

    def inward(face, e):
        """Kenardan yüzeyin içine bakan, yüzey düzlemindeki birim vektör."""
        n = face.info["normal"]
        a, b = e.info["start"], e.info["end"]
        d = norm([b[i] - a[i] for i in range(3)])
        t = norm(cross(n, d))
        if face.id not in outlines:
            segs = []
            for x in edges:
                i = x.info
                if face.id in i.get("faces", []) and i.get("start") and i.get("end") and math.dist(i["start"], i["end"]) > 1e-3:
                    p = [i["start"], i["mid"], i["end"]]
                    segs += [(p[0], p[1]), (p[1], p[2])]
            outlines[face.id] = segs
        # yüzey düzleminde (d, t) eksenleriyle ışın sayma; başlangıç: kenarın ortasından çok az içeri
        m = [(a[i] + b[i]) / 2 for i in range(3)]
        eps = 1e-3 * math.dist(a, b)
        u0, v0 = dot(m, d) + 0.137 * math.dist(a, b), dot(m, t) + eps
        hits = 0
        for p, q in outlines[face.id]:
            (u1, v1), (u2, v2) = (dot(p, d), dot(p, t)), (dot(q, d), dot(q, t))
            if (u1 > u0) != (u2 > u0) and v0 < v1 + (u0 - u1) * (v2 - v1) / (u2 - u1):
                hits += 1
        return t if hits % 2 else [-x for x in t]

    progress = True
    while progress:
        progress = False
        for e in lines:
            i, j = [x for x in dict.fromkeys(e.info["faces"]) if x in planar][:2]
            if (i in known) == (j in known):
                continue
            g, f = (planar[i], planar[j]) if i in known else (planar[j], planar[i])
            sg, sf = dot(g.info["normal"], inward(f, e)), dot(f.info["normal"], inward(g, e))
            if abs(sg) < 1e-3 or abs(sf) < 1e-3:
                continue  # aynı düzlemdeki komşular bir şey söylemez
            if sg * sf < 0:
                f.info["normal"] = vec3([-x for x in f.info["normal"]])
            f.info["normal_confidence"] = "high"
            known.add(f.id)
            progress = True
        if not progress:
            progress = _through_cylinders(faces, edges, known)


def axis_of(name: str) -> tuple[float, float, float]:
    try:
        return AXES[name.upper().lstrip("+-")]
    except KeyError:
        raise ToolError(f"Bilinmeyen eksen '{name}'.", hint="X, Y veya Z kullanın.") from None


@dataclass
class Item:
    id: str
    key: str
    ref: Any
    info: dict = field(default_factory=dict)


class Topology:
    def __init__(self, session: CatiaSession, doc, part, body):
        self.s = session
        self.doc = doc
        self.part = part
        self.body = body
        self.spa = session.spa(doc)
        self._faces: list[Item] | None = None
        self._edges: list[Item] | None = None

    # ------------------------------------------------------------- arama
    def _search(self, what: str) -> list[tuple[Any, str, tuple]]:
        """(referans, tür, ölçüm satırı) listesi; ölçüm satırı _VB_MEASURE_ALL'daki sıradadır."""
        sel = self.doc.Selection
        keep = [sel.Item(i).Value for i in range(1, sel.Count + 1)]
        try:
            sel.Clear()
            sel.Add(self.body)
            sel.Search(f"Topology.{what},sel")
            if not sel.Count:
                return []
            code = _VB_MEASURE_ALL.replace("{body}", _VB_FACE if what == "CGMFace" else _VB_EDGE)
            try:
                rows = self.s.app.SystemService.Evaluate(code, 0, "f", [self.spa, sel])
            except pywintypes.com_error as exc:
                raise ToolError(f"Topoloji okunamadı: {exc}") from None
            return [(sel.Item(i).Reference, sel.Item(i).Type, rows[i - 1]) for i in range(1, sel.Count + 1)]
        finally:
            sel.Clear()
            for v in keep:
                try:
                    sel.Add(v)
                except pywintypes.com_error:
                    pass

    def _id_for(self, key: str, prefix: str) -> str:
        dk = self.s.doc_key(self.doc)
        ids = self.s.topo_ids.setdefault(dk, {})
        if key not in ids:
            counters = self.s.topo_counters.setdefault(dk, {})
            counters[prefix] = counters.get(prefix, 0) + 1
            ids[key] = f"{prefix}{counters[prefix]}"
        return ids[key]

    # ------------------------------------------------------------- yüzeyler
    def faces(self) -> list[Item]:
        if self._faces is not None:
            return self._faces
        items: list[Item] = []
        for ref, typ, (name, _g, radius, area, plane, cog, *_) in self._search("CGMFace"):
            key = brep_key(name)
            if not key.startswith("RSur:(Face:"):
                continue
            info: dict = {"type": FACE_TYPES.get(typ, typ)}
            if area is not None:
                info["area_mm2"] = r3(area * 1e6)
            info["center"] = vec3(cog) if cog is not None else None
            if typ == "PlanarFace" and plane is not None:
                info["_normal_raw"] = norm(cross(plane[3:6], plane[6:9]))
            elif typ in ("CylindricalFace", "SphericalFace", "ConicalFace") and radius is not None:
                info["radius"] = r3(radius)
            info["features"] = source_features(key)
            items.append(Item(self._id_for(key, "F"), key, ref, info))
        self._orient_normals(items)
        self._faces = items
        if any(it.info.get("normal_confidence") == "estimated" for it in items):
            propagate_normals(items, self.edges())
        return items

    def _orient_normals(self, items: list[Item]) -> None:
        """GetPlane normali dış yönü garanti etmez (R20'de alt yüz +Z döndü).
        Eksene hizalı yüzeylerde: tüm yüzey merkezlerinin en uç değerinde ise
        dış yön kesindir; değilse gövde ağırlık merkezine göre tahmin edilir."""
        centers = [it.info["center"] for it in items if it.info.get("center")]
        from .measure import body_cog as _body_cog

        try:
            body_cog = _body_cog(self.s, self.doc, self.part, self.body)
        except pywintypes.com_error:
            body_cog = None
        for it in items:
            n = it.info.pop("_normal_raw", None)
            c = it.info.get("center")
            if n is None or c is None:
                continue
            confidence = "estimated"
            k = max(range(3), key=lambda i: abs(n[i]))
            if abs(n[k]) > 0.999 and centers:
                hi = max(cc[k] for cc in centers)
                lo = min(cc[k] for cc in centers)
                sign = 1.0 if n[k] > 0 else -1.0
                if abs(c[k] - hi) < 1e-6 and hi - lo > 1e-6:
                    n = [x * sign for x in n]
                    confidence = "high"
                elif abs(c[k] - lo) < 1e-6 and hi - lo > 1e-6:
                    n = [-x * sign for x in n]
                    confidence = "high"
            if confidence == "estimated" and body_cog is not None:
                if dot(n, [c[i] - body_cog[i] for i in range(3)]) < 0:
                    n = [-x for x in n]
            it.info["normal"] = vec3(n)
            it.info["normal_confidence"] = confidence

    # ------------------------------------------------------------- kenarlar
    def edges(self) -> list[Item]:
        if self._edges is not None:
            return self._edges
        faces = self.faces()
        items: list[Item] = []
        for ref, _typ, (name, gname, radius, length, pts, centre, *_) in self._search("CGMEdge"):
            key = brep_key(name)
            if not key.startswith("REdge:(Edge:"):
                continue  # sketch telleri vb.
            info: dict = {"type": {10: "line", 9: "circle", 8: "curve"}.get(int(gname or 0), "curve")}
            if length is not None:
                info["length"] = r3(length)  # R20: Measurable.Length mm döner (Volume m³, Area m² aksine)
            if pts is not None:
                info["start"], info["mid"], info["end"] = vec3(pts[0:3]), vec3(pts[3:6]), vec3(pts[6:9])
                if info["type"] == "line":
                    info["direction"] = vec3(norm([pts[6] - pts[0], pts[7] - pts[1], pts[8] - pts[2]]))
            if info["type"] == "circle" and radius is not None and centre is not None:
                info["radius"], info["center"] = r3(radius), vec3(centre)
            info["faces"] = [f.id for f in faces if face_core(f.key) in key]
            items.append(Item("", key, ref, info))
        # Dizi (pattern) kopyalarının kenarları R20'de AYNI ada sahip olabiliyor: kimlik karışmasın diye konum eklenir.
        names = Counter(it.key for it in items)
        for k, it in enumerate(items):
            if names[it.key] > 1:
                at = it.info.get("center") or it.info.get("mid")
                it.key += f"@{at}" if at else f"@{k}"
            it.id = self._id_for(it.key, "E")
        attach_circles(faces, items)
        self._edges = items
        return items

    # ------------------------------------------------------------- dışa veri
    @staticmethod
    def public(it: Item) -> dict:
        d = {"id": it.id}
        d.update({k: v for k, v in it.info.items() if not k.startswith("_")})
        return d

    # ------------------------------------------------------------- seçiciler
    def resolve_faces(self, selector, many: bool = False) -> list[Item]:
        return self._resolve(selector, self.faces(), "face", many)

    def resolve_edges(self, selector, many: bool = True) -> list[Item]:
        return self._resolve(selector, self.edges(), "edge", many)

    def _by_id(self, ident: str, pool: list[Item], kind: str) -> Item:
        letters = self.s.face_letters.get(self.s.doc_key(self.doc), {}) if kind == "face" else {}
        ident = letters.get(ident, ident)  # İncele'nin verdiği yüzey harfi de (A, B…) kimlik yerine geçer
        for it in pool:
            if it.id == ident:
                return it
        raise ToolError(
            f"{ident} kimlikli {('yüzey' if kind == 'face' else 'kenar')} gövdede artık yok (topoloji değişmiş olabilir).",
            hint="list_topology ile güncel listeyi alın ya da konum tabanlı seçici (near/axis/side) kullanın.",
        )

    def _resolve(self, selector, pool: list[Item], kind: str, many: bool) -> list[Item]:
        if isinstance(selector, str):
            return [self._by_id(selector, pool, kind)]
        if isinstance(selector, list):
            out: list[Item] = []
            for s in selector:
                for it in self._resolve(s, pool, kind, many=True):
                    if it not in out:
                        out.append(it)
            return out
        if not isinstance(selector, dict):
            raise ToolError(f"Geçersiz seçici: {selector!r}")
        if "id" in selector:
            return [self._by_id(selector["id"], pool, kind)]
        if "ids" in selector:
            return [self._by_id(i, pool, kind) for i in selector["ids"]]

        cand = list(pool)
        typ = selector.get("type")
        if typ:
            cand = [it for it in cand if it.info.get("type") == typ]
        feat = selector.get("feature")
        if feat:
            cand = [it for it in cand if feat in (it.info.get("features") or source_features(it.key))]
        if kind == "face" and selector.get("axis"):
            ax = axis_of(selector["axis"])
            cand = [it for it in cand if it.info.get("normal") and abs(dot(it.info["normal"], ax)) > 0.999]
            if selector["axis"].startswith(("+", "-")):
                sg = -1 if selector["axis"].startswith("-") else 1
                cand = [it for it in cand if dot(it.info["normal"], ax) * sg > 0]
        if kind == "edge":
            if selector.get("parallel_to"):
                ax = axis_of(selector["parallel_to"])
                cand = [it for it in cand if it.info.get("direction") and abs(dot(it.info["direction"], ax)) > 0.999]
            if selector.get("on_face") is not None:
                fids = {f.id for f in self.resolve_faces(selector["on_face"], many=True)}
                cand = [it for it in cand if fids & set(it.info.get("faces", []))]
            if selector.get("between") is not None:
                a, b = selector["between"]
                fa = {f.id for f in self.resolve_faces(a, many=True)}
                fb = {f.id for f in self.resolve_faces(b, many=True)}
                cand = [it for it in cand if fa & set(it.info["faces"]) and fb & set(it.info["faces"])]
        if selector.get("radius") is not None:
            cand = [it for it in cand if it.info.get("radius") is not None and abs(it.info["radius"] - selector["radius"]) < 1e-3]

        def pos(it):
            return it.info.get("center") or it.info.get("mid")

        side = selector.get("side")
        if side and cand:
            ax = axis_of(selector.get("axis") or selector.get("side_axis") or "Z")
            vals = [dot(pos(it), ax) for it in cand if pos(it)]
            target = max(vals) if side == "max" else min(vals)
            cand = [it for it in cand if pos(it) and abs(dot(pos(it), ax) - target) < 1e-4]
        near = selector.get("near")
        if near is not None and cand:
            cand.sort(key=lambda it: math.dist(pos(it), near) if pos(it) else 1e30)
            if len(cand) > 1 and not selector.get("all"):
                # Merkez uzaklığı uzun/kesik yüzeylerde yanıltır (merkezi uzakta kalan ama noktanın tam üstündeki
                # yüzey yerine merkezi yakın başka bir yüzey seçilir). Gerçek nokta–öğe uzaklığıyla yeniden sırala.
                cand = self._sort_by_true_distance(cand, near)
            if not selector.get("all"):
                cand = cand[:1]
        if not cand:
            raise ToolError(
                f"Seçiciye uyan {('yüzey' if kind == 'face' else 'kenar')} yok: {selector}",
                hint="list_topology ile mevcut yüzey/kenarlara bakın.",
            )
        if not many and len(cand) > 1:
            raise ToolError(
                f"Seçici {len(cand)} {('yüzey' if kind == 'face' else 'kenar')} buldu, tek bir tane bekleniyordu: {[c.id for c in cand][:12]}",
                hint="near, side veya id ile daraltın.",
            )
        return cand

    NEAR_REFINE_LIMIT = 60

    def _sort_by_true_distance(self, cand: list[Item], near) -> list[Item]:
        """Adayları `near` noktasına olan gerçek en kısa uzaklığa göre sıralar (geçici nokta + GetMinimumDistance).
        Ölçüm yapılamazsa merkez sıralaması korunur."""
        head, tail = cand[:self.NEAR_REFINE_LIMIT], cand[self.NEAR_REFINE_LIMIT:]
        part = self.part
        try:
            in_work = part.InWorkObject
        except pywintypes.com_error:
            in_work = None
        hb = None
        try:
            hb = part.HybridBodies.Add()
            hb.Name = "_secici_gecici"
            pt = part.HybridShapeFactory.AddNewPointCoord(*map(float, near))
            hb.AppendHybridShape(pt)
            part.UpdateObject(pt)
            pref = self.s.ref(part, pt)
            dists = {}
            for idx, it in enumerate(head):
                try:
                    dists[idx] = self.spa.GetMeasurable(it.ref).GetMinimumDistance(pref)
                except pywintypes.com_error:
                    dists[idx] = math.inf
            if all(math.isinf(d) for d in dists.values()):
                return cand
            order = sorted(range(len(head)), key=lambda i: (dists[i], i))  # eşitlikte merkez sırası
            return [head[i] for i in order] + tail
        except pywintypes.com_error:
            return cand
        finally:
            if hb is not None:
                try:
                    self.s.delete_objects(self.doc, [hb])
                except pywintypes.com_error:
                    pass
            if in_work is not None:
                try:
                    part.InWorkObject = in_work
                except pywintypes.com_error:
                    pass


def describe_face(info: dict) -> str:
    parts = [info.get("type", "?")]
    n = info.get("normal")
    if n:
        k = max(range(3), key=lambda i: abs(n[i]))
        if abs(n[k]) > 0.999:
            parts.append(f"normal {'+' if n[k] > 0 else '-'}{'XYZ'[k]} @ {'xyz'[k]}={info['center'][k]}")
    if info.get("radius") is not None:
        parts.append(f"r={info['radius']}")
    return ", ".join(parts)
