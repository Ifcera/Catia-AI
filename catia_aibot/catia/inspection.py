"""İnceleme: parçanın ölçülerini topolojiden çıkarır ve CATIA'daki parçanın üzerinde gösterir.

İki bölüm:
1) analyze(): yüzey harfleri (A, B…), delikler (D1…), miller (M1…), radyüsler ve kenar ölçüleri. Yalnız hesap yapar;
   "İncele" gösterimi, asistanın inspect_part aracı ve teknik resim aynı sonucu kullanır.
2) show() / clear(): ölçüleri geçici bir set ve güdülen kısıtlarla çizer, sonra iz bırakmadan siler.

R20'de doğrulananlar:
- Part.Constraints.AddBiEltCst(1, nokta, nokta) + Mode=1 parçada "(58)" biçiminde görünür; ek lisans istemez.
  Doğrudan yüzler arasında kurulan ölçü 0 / "yanlış değer" verebiliyor, bu yüzden geçici noktalar kullanılır.
- Silindirik yüze AddMonoEltCst(14) çapı/yarıçapı gösterir.
- 3D yazı FT&A lisansı istediği için harfler kısa çizgilerle (polyline) çizilir.

Yüzey çerçevesi: yüzeye DIŞARIDAN bakılır. Yan yüzlerde yukarı = +Z; üst yüzde yukarı = +Y,
alt yüzde −Y (CATIA'nın üst/alt görünüşleriyle aynı; ikisinde de sağ = +X).
"soldan" ve "alttan" bu çerçevede sol-alt köşeden ölçülür.
"""
from __future__ import annotations

import math

import pywintypes

from .errors import ToolError, com_error_text
from .measure import bounding_box
from .session import CatiaSession, cross, dot, norm, r3, vec3
from .topology import Item, Topology

SET_NAME = "__inceleme"
CST_PREFIX = "Inceleme."
MAX_LETTERS = 40
MAX_DIMS = 150


# =================================================================== geometri (CATIA gerekmez)
def face_axes(n) -> tuple[list[float], list[float]]:
    """Yüzeye dışarıdan bakınca (sağ, yukarı) birim vektörleri."""
    n = norm(n)
    up = [0.0, 1.0 if n[2] > 0 else -1.0, 0.0] if abs(n[2]) > 0.99 else [0.0, 0.0, 1.0]
    d = dot(up, n)
    up = norm([up[i] - d * n[i] for i in range(3)])
    return norm(cross(up, n)), up


def _edge_points(info: dict, right, up) -> list:
    pts = [info[k] for k in ("start", "mid", "end") if info.get(k)]
    if info.get("type") == "circle" and info.get("center") and info.get("radius") and _is_full_circle(info):
        c, r = info["center"], info["radius"]
        pts += [[c[i] + s * r * d[i] for i in range(3)] for d in (right, up) for s in (1, -1)]
    return pts


def _is_full_circle(info: dict) -> bool:
    return info.get("length", 0) >= 0.98 * 2 * math.pi * info.get("radius", math.inf)


def face_frame(face: Item, edges: list[Item]) -> dict | None:
    """Düzlemsel yüzeyin çerçevesi: sol-alt köşe, sağ/yukarı yönleri, genişlik, yükseklik, merkez."""
    n = face.info.get("normal")
    if not n:
        return None
    right, up = face_axes(n)
    pts = [p for e in edges if face.id in e.info.get("faces", []) for p in _edge_points(e.info, right, up)]
    # Tam daireler iki yay olarak bölünmüş olabilir: üç noktası çapı kaçırabilir; merkez ± yarıçapı da ekle
    for c, r, frac in circles_on(face, edges):
        if frac >= 0.98:
            pts += [[c[i] + s * r * d[i] for i in range(3)] for d in (right, up) for s in (1, -1)]
    if not pts:
        return None
    us, vs = [dot(p, right) for p in pts], [dot(p, up) for p in pts]
    h = dot(pts[0], n)
    corner = [min(us) * right[i] + min(vs) * up[i] + h * n[i] for i in range(3)]
    w, ht = max(us) - min(us), max(vs) - min(vs)
    return {"corner": corner, "right": right, "up": up, "normal": norm(n), "width": w, "height": ht,
            "center": [corner[i] + right[i] * w / 2 + up[i] * ht / 2 for i in range(3)]}


def frame_point(fr: dict, left: float, bottom: float) -> list[float]:
    """Yüzey üzerinde soldan/alttan verilen noktanın parça koordinatı."""
    return [fr["corner"][i] + fr["right"][i] * left + fr["up"][i] * bottom for i in range(3)]


def frame_coords(fr: dict, p) -> tuple[float, float]:
    rel = [p[i] - fr["corner"][i] for i in range(3)]
    return dot(rel, fr["right"]), dot(rel, fr["up"])


def circles_on(face: Item, edges: list[Item]) -> list[tuple[list[float], float, float]]:
    """Yüzeyin daire kenarları: (merkez, yarıçap, dolu oran). Aynı dairenin parçaları birleştirilir."""
    acc: dict[tuple, list] = {}
    for e in edges:
        i = e.info
        if face.id in i.get("faces", []) and i.get("type") == "circle" and i.get("center") and i.get("radius"):
            key = (tuple(round(c, 2) for c in i["center"]), round(i["radius"], 2))
            acc.setdefault(key, [i["center"], i["radius"], 0.0])[2] += i.get("length", 0.0)
    return [(c, r, length / (2 * math.pi * r)) for c, r, length in acc.values() if r > 0]


def cylinders(faces: list[Item], edges: list[Item], frames: dict[str, dict]) -> tuple[list[dict], list[dict], list[dict]]:
    """Silindirik yüzleri (delikler, dış silindirler, radyüsler) olarak ayırır."""
    planar = {f.id: f for f in faces if f.info.get("type") == "planar" and f.id in frames}
    holes, bosses, rounds = [], [], []
    done = set()
    for f in faces:
        if f.info.get("type") != "cylindrical" or not f.info.get("radius"):
            continue
        r = f.info["radius"]
        cs = [c for c in circles_on(f, edges) if abs(c[1] - r) < 0.01]
        # Tam silindir iki yarım yüz olarak gelebilir: yayları aynı merkezli komşu yüzlerle birlikte say
        same = [g for g in faces if g.info.get("type") == "cylindrical" and abs((g.info.get("radius") or 0) - r) < 1e-3]
        full = []
        for c, _, _ in cs:
            total = sum(fr for g in same for c2, r2, fr in circles_on(g, edges) if math.dist(c, c2) < 0.01 and abs(r2 - r) < 0.01)
            if total >= 0.98:
                full.append(c)
        if len(full) < 1:
            rounds.append({"face": f.id, "radius": r})
            continue
        ends = max(((a, b) for a in full for b in full), key=lambda ab: math.dist(*ab))
        if math.dist(*ends) < 1e-6:  # tek ucu daire (öbür ucu başka bir şekille kesişiyor)
            ends = (full[0], None)
        key = tuple(sorted(tuple(round(x, 2) for x in e) for e in ends if e))
        if (key, round(r, 2)) in done:
            continue
        done.add((key, round(r, 2)))
        # uçlara komşu düzlemler; işaret: +1 normal silindirden dışa, −1 içe bakıyor
        sides, external = [], False
        for a, b in ((ends[0], ends[1]), (ends[1], ends[0])):
            if a is None:
                sides.append(None)
                continue
            found = None
            for g in planar.values():
                if not any(math.dist(c, a) < 0.01 and abs(r2 - r) < 0.01 for c, r2, _ in circles_on(g, edges)):
                    continue
                sg = 1 if b is None else (1 if dot(g.info["normal"], [a[i] - b[i] for i in range(3)]) > 0 else -1)
                fr = frames[g.id]
                snug = fr["width"] <= 2 * r + 0.02 and fr["height"] <= 2 * r + 0.02
                if sg > 0 and snug:
                    external = True
                if found is None or sg > found[1]:
                    found = (g.id, sg, snug)
            sides.append(found)
        depth = math.dist(*ends) if ends[1] else None
        rec = {"face": f.id, "diameter": 2 * r, "depth": depth, "_ends": ends}
        if external:
            bosses.append(rec)
            continue
        mouth = 0 if sides[0] and sides[0][1] > 0 else 1 if sides[1] and sides[1][1] > 0 else 0
        other = sides[1 - mouth]
        if ends[mouth] is None:
            mouth = 1 - mouth
        rec["center"] = ends[mouth]
        rec["through"] = bool(ends[1]) and bool(sides[mouth]) and bool(other) and sides[mouth][1] > 0 and other[1] > 0
        if sides[mouth] and sides[mouth][1] > 0:
            rec["on_face"] = sides[mouth][0]
        if other and other[1] < 0 and other[2]:
            rec["_floor"] = other[0]  # kör deliğin dibi / havşa basamağı: harf konmaz
        holes.append(rec)
    return holes, bosses, rounds


def linear_dims(edges: list[Item], faces: list[Item], size, tol: float = 0.01) -> list[dict]:
    """Doğru kenar ölçüleri; aynı doğrultudaki aynı aralık bir kez gösterilir, dış ölçüyle aynı olanlar atlanır."""
    cyl = {f.id for f in faces if f.info.get("type") != "planar"}
    best: dict[tuple, dict] = {}
    for e in edges:
        i = e.info
        if i.get("type") != "line" or not i.get("start") or not i.get("end"):
            continue
        fs = i.get("faces", [])
        if fs and all(x in cyl for x in fs):  # silindirin dikiş çizgisi ölçü değildir
            continue
        a, b = i["start"], i["end"]
        length = math.dist(a, b)
        if length < tol:
            continue
        d = [abs(x) for x in norm([b[k] - a[k] for k in range(3)])]
        k = max(range(3), key=lambda j: d[j])
        if d[k] > 0.9999:
            lo, hi = sorted((a[k], b[k]))
            if abs(length - size[k]) < tol:
                continue
            key = ("xyz"[k], round(lo, 2), round(hi, 2))
        else:
            key = ("egik", *(round(x, 2) for x in d), round(length, 2))
        out = sum(abs(x) for x in a) + sum(abs(x) for x in b)  # dışta kalan kenar daha okunaklı
        if key not in best or out > best[key]["_out"]:
            best[key] = {"a": a, "b": b, "length": length, "_out": out}
    return sorted(best.values(), key=lambda x: -x["length"])


def point_in_outline(p, segs) -> bool:
    """Nokta, kenar parçalarının çevrelediği bölgede mi? (ışın sayma; kenar yoksa, ör. tam daire yüzey, evet)"""
    if not segs:
        return True
    x, y = p[0] + 1.3e-4, p[1] + 1.7e-4  # köşe/kenar üstüne denk gelmesin
    hits = sum(1 for (x1, y1), (x2, y2) in segs
               if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1))
    return hits % 2 == 1


def letter_name(i: int) -> str:
    return chr(65 + i) if i < 26 else chr(65 + i // 26 - 1) + chr(65 + i % 26)


# =================================================================== analiz
def assign_letters(s: CatiaSession, doc, faces: list[Item]) -> dict[str, str]:
    """Yüzey kimliği -> harf. Bir kez verilen harf oturum boyunca değişmez; yeni yüzeyler sıradaki harfi alır."""
    known = s.face_letters.setdefault(s.doc_key(doc), {})  # harf -> kimlik
    have = {fid: ltr for ltr, fid in known.items()}

    def order(f):
        n = f.info.get("normal") or [0, 0, 0]
        k = max(range(3), key=lambda i: abs(n[i]))
        rank = {(2, 1): 0, (2, -1): 1, (0, 1): 2, (0, -1): 3, (1, 1): 4, (1, -1): 5}.get((k, 1 if n[k] > 0 else -1), 6)
        return (0 if abs(n[k]) > 0.999 else 1, -(f.info.get("area_mm2") or 0) if rank == 6 else rank, -(f.info.get("area_mm2") or 0))

    # önce her ana yönün en büyük yüzü (üst A, alt B, …), sonra kalanlar alana göre
    first, rest, seen = [], [], set()
    for f in sorted(faces, key=order):
        o = order(f)[1] if order(f)[0] == 0 else None
        if o is not None and o not in seen:
            seen.add(o)
            first.append(f)
        else:
            rest.append(f)
    i = 0
    for f in first + sorted(rest, key=lambda f: -(f.info.get("area_mm2") or 0)):
        if f.id in have:
            continue
        while letter_name(i) in known:
            i += 1
        known[letter_name(i)] = f.id
        have[f.id] = letter_name(i)
    return {f.id: have[f.id] for f in faces}


def analyze(s: CatiaSession, doc, part, body) -> dict:
    topo = Topology(s, doc, part, body)
    faces, edges = topo.faces(), topo.edges()
    if not faces:
        raise ToolError("Gövdede ölçülecek katı yok.", hint="Önce bir parça modelleyin ya da doğru gövdeyi seçin.")
    bb = bounding_box(s, doc, part, body)
    frames = {}
    for f in faces:
        if f.info.get("type") == "planar":
            fr = face_frame(f, edges)
            if fr:
                frames[f.id] = fr
    planar = [f for f in faces if f.id in frames]
    letters = assign_letters(s, doc, planar)
    holes, bosses, rounds = cylinders(faces, edges, frames)
    for h in holes:
        fr = frames.get(h.get("on_face"))
        if fr:
            h["left"], h["bottom"] = frame_coords(fr, h["center"])
    holes.sort(key=lambda h: (letters.get(h.get("on_face"), "~"), round(h.get("bottom", 0), 1), round(h.get("left", 0), 1)))
    return {"topo": topo, "faces": planar, "all_faces": faces, "edges": edges, "bbox": bb, "frames": frames,
            "letters": letters, "holes": holes, "bosses": bosses, "rounds": rounds,
            "linear": linear_dims(edges, faces, bb["size"])}


def report(a: dict) -> dict:
    """Analizin kullanıcıya/modele verilecek özeti (mm)."""
    L = a["letters"]
    groups: dict[float, int] = {}
    for r in a["rounds"]:
        groups[r3(r["radius"])] = groups.get(r3(r["radius"]), 0) + 1
    faces = []
    for f in sorted(a["faces"], key=lambda f: (len(L[f.id]), L[f.id])):
        fr = a["frames"][f.id]
        faces.append({"face": L[f.id], "id": f.id, "normal": vec3(fr["normal"]), "width": r3(fr["width"]),
                      "height": r3(fr["height"]), "center": vec3(fr["center"]), "left_bottom_corner": vec3(fr["corner"])})
    holes = []
    for i, h in enumerate(a["holes"], start=1):
        d = {"hole": f"D{i}", "diameter": r3(h["diameter"]), "through": h.get("through", False)}
        if h.get("depth") is not None:
            d["depth"] = r3(h["depth"])
        if h.get("on_face"):
            fr = a["frames"][h["on_face"]]
            d.update(face=L[h["on_face"]], from_left=r3(h["left"]), from_bottom=r3(h["bottom"]),
                     from_right=r3(fr["width"] - h["left"]), from_top=r3(fr["height"] - h["bottom"]))
        d["center"] = vec3(h["center"])
        holes.append(d)
    out = {"units": "mm", "size": a["bbox"]["size"], "faces": faces, "holes": holes}
    if a["bosses"]:
        out["cylinders"] = [{"cylinder": f"M{i}", "diameter": r3(b["diameter"]),
                             "length": r3(b["depth"]) if b["depth"] is not None else None}
                            for i, b in enumerate(a["bosses"], start=1)]
    if groups:
        out["radii"] = [{"radius": r, "count": n} for r, n in sorted(groups.items())]
    out["edge_lengths"] = [r3(d["length"]) for d in a["linear"]][:60]
    return out


# =================================================================== parça üzerinde gösterme
# Harf çizgileri 0–4 (genişlik) × 0–6 (yükseklik) ızgarasında
FONT = {
    "A": [[(0, 0), (2, 6), (4, 0)], [(0.8, 2.3), (3.2, 2.3)]],
    "B": [[(0, 0), (0, 6), (3, 6), (4, 5), (4, 4), (3, 3.2), (0, 3.2)], [(3, 3.2), (4, 2.2), (4, 1), (3, 0), (0, 0)]],
    "C": [[(4, 5), (3, 6), (1, 6), (0, 5), (0, 1), (1, 0), (3, 0), (4, 1)]],
    "D": [[(0, 0), (0, 6), (2.6, 6), (4, 4.5), (4, 1.5), (2.6, 0), (0, 0)]],
    "E": [[(4, 6), (0, 6), (0, 0), (4, 0)], [(0, 3.2), (3, 3.2)]],
    "F": [[(4, 6), (0, 6), (0, 0)], [(0, 3.2), (3, 3.2)]],
    "G": [[(4, 5), (3, 6), (1, 6), (0, 5), (0, 1), (1, 0), (3, 0), (4, 1), (4, 2.8), (2.4, 2.8)]],
    "H": [[(0, 0), (0, 6)], [(4, 0), (4, 6)], [(0, 3), (4, 3)]],
    "I": [[(2, 0), (2, 6)], [(1, 0), (3, 0)], [(1, 6), (3, 6)]],
    "J": [[(4, 6), (4, 1), (3, 0), (1, 0), (0, 1)]],
    "K": [[(0, 0), (0, 6)], [(4, 6), (0, 2.6)], [(1.4, 3.8), (4, 0)]],
    "L": [[(0, 6), (0, 0), (4, 0)]],
    "M": [[(0, 0), (0, 6), (2, 2.5), (4, 6), (4, 0)]],
    "N": [[(0, 0), (0, 6), (4, 0), (4, 6)]],
    "O": [[(1, 0), (0, 1), (0, 5), (1, 6), (3, 6), (4, 5), (4, 1), (3, 0), (1, 0)]],
    "P": [[(0, 0), (0, 6), (3, 6), (4, 5), (4, 3.8), (3, 2.8), (0, 2.8)]],
    "Q": [[(1, 0), (0, 1), (0, 5), (1, 6), (3, 6), (4, 5), (4, 1), (3, 0), (1, 0)], [(2.4, 1.6), (4.3, -0.4)]],
    "R": [[(0, 0), (0, 6), (3, 6), (4, 5), (4, 3.8), (3, 2.8), (0, 2.8)], [(2, 2.8), (4, 0)]],
    "S": [[(4, 5), (3, 6), (1, 6), (0, 5), (0, 4), (1, 3.2), (3, 2.8), (4, 2), (4, 1), (3, 0), (1, 0), (0, 1)]],
    "T": [[(0, 6), (4, 6)], [(2, 6), (2, 0)]],
    "U": [[(0, 6), (0, 1), (1, 0), (3, 0), (4, 1), (4, 6)]],
    "V": [[(0, 6), (2, 0), (4, 6)]],
    "W": [[(0, 6), (1, 0), (2, 4), (3, 0), (4, 6)]],
    "X": [[(0, 0), (4, 6)], [(0, 6), (4, 0)]],
    "Y": [[(0, 6), (2, 3), (4, 6)], [(2, 3), (2, 0)]],
    "Z": [[(0, 6), (4, 6), (0, 0), (4, 0)]],
}


def stroke_outlines(letter: str, thick: float = 1.0) -> list[list[tuple[float, float]]]:
    """Harfin kalın çizgilerinin kapalı dış hatları (ızgara birimi). Uzun çizgiler en fazla 3 parçalık dilimlere bölünür;
    böylece hiçbir dış hat kendine değmez ve her biri tek bir dolu yüzey olabilir."""
    out = []
    for stroke in FONT[letter]:
        for k in range(0, len(stroke) - 1, 3):
            out.append(thick_polyline(stroke[k:k + 4], thick))
    return out


def thick_polyline(pts, thick: float) -> list[tuple[float, float]]:
    h = thick / 2
    dirs = []
    for a, b in zip(pts, pts[1:]):
        n = math.dist(a, b)
        dirs.append(((b[0] - a[0]) / n, (b[1] - a[1]) / n))
    left, right = [], []
    for i, p in enumerate(pts):
        d0, d1 = dirs[max(i - 1, 0)], dirs[min(i, len(dirs) - 1)]
        n0, n1 = (-d0[1], d0[0]), (-d1[1], d1[0])
        k = h / max(0.35, (1 + n0[0] * n1[0] + n0[1] * n1[1]) / 2)  # köşede gönye payı (çok sivri köşede sınırlı)
        m = ((n0[0] + n1[0]) / 2 * k, (n0[1] + n1[1]) / 2 * k)
        e = (-d1[0] * h, -d1[1] * h) if i == 0 else (d0[0] * h, d0[1] * h) if i == len(pts) - 1 else (0, 0)
        left.append((p[0] + m[0] + e[0], p[1] + m[1] + e[1]))
        right.append((p[0] - m[0] + e[0], p[1] - m[1] + e[1]))
    return left + right[::-1]


# Çizim, CATIA'nın içinde çalışan tek betikle yapılır: nokta/çizgi başına ayrı COM çağrısı ~20 kat yavaştı (ölçüldü).
# Harfler dolu yüzeydir (çizgi olsaydı parçanın arkasındakiler de öne geçerdi); sınır çizgileri ve noktaları ağaca girmez.
_VB_FILLS = """Public Function f(doc, hb, coords, sizes, colors)
 Dim part, hsf, sel, i, k, p, pl, fl, c
 Set part = doc.Part : Set hsf = part.HybridShapeFactory : Set sel = doc.Selection
 sel.Clear
 c = 0
 For i = 0 To UBound(sizes)
  Set pl = hsf.AddNewPolyline()
  For k = 1 To sizes(i)
   Set p = hsf.AddNewPointCoord(coords(c), coords(c + 1), coords(c + 2))
   pl.InsertElement part.CreateReferenceFromObject(p), k
   c = c + 3
  Next
  pl.Closure = True
  Set fl = hsf.AddNewFill()
  fl.AddBound part.CreateReferenceFromObject(pl)
  hb.AppendHybridShape fl
 Next
 part.UpdateObject hb
 For k = 0 To 1
  sel.Clear
  For c = 0 To UBound(sizes)
   If colors(c) = k Then sel.Add hb.HybridShapes.Item(c + 1)
  Next
  If sel.Count > 0 Then
   If k = 0 Then
    sel.VisProperties.SetRealColor 255, 90, 0, 1
   Else
    sel.VisProperties.SetRealColor 40, 120, 255, 1
   End If
  End If
 Next
 sel.Clear
 f = i
End Function
"""
_VB_DIMS = """Public Function f(doc, hb, coords, faces, prefix)
 On Error Resume Next
 Dim part, hsf, cs, sel, i, j, c, n, q(1), pts, loc(2)
 Set part = doc.Part : Set hsf = part.HybridShapeFactory : Set cs = part.Constraints : Set sel = doc.Selection
 n = 0
 sel.Clear
 For i = 0 To (UBound(coords) + 1) / 9 - 1
  For j = 0 To 1
   Set q(j) = hsf.AddNewPointCoord(coords(9 * i + 3 * j), coords(9 * i + 3 * j + 1), coords(9 * i + 3 * j + 2))
   hb.AppendHybridShape q(j) : part.UpdateObject q(j) : sel.Add q(j)
  Next
  Err.Clear
  Set c = cs.AddBiEltCst(1, part.CreateReferenceFromObject(q(0)), part.CreateReferenceFromObject(q(1)))
  If Err.Number = 0 Then
   n = n + 1 : c.Name = prefix & n : c.Mode = 1
   c.SetConstraintVisuLocation coords(9 * i + 6), coords(9 * i + 7), coords(9 * i + 8)
  End If
 Next
 If sel.Count > 0 Then sel.VisProperties.SetShow 1
 sel.Clear
 For i = 0 To UBound(faces)
  Err.Clear
  Set c = cs.AddMonoEltCst(14, faces(i))
  If Err.Number = 0 Then n = n + 1 : c.Name = prefix & n : c.Mode = 1
 Next
 f = n
End Function
"""


class _Drawer:
    """Çizilecekleri toplar; finish() hepsini birden CATIA'da kurar."""

    def __init__(self, s, doc, part, a: dict):
        self.s, self.doc, self.part, self.a = s, doc, part, a
        self.fills: list[tuple[int, list]] = []   # (0 harf | 1 köşe işareti, çokgen)
        self.dims: list[tuple] = []               # (a, b, yazı konumu)
        self.radii: list[Item] = []
        self.n = 0
        size = a["bbox"]["size"]
        self.diag = math.sqrt(sum(x * x for x in size)) or 1.0
        self.mid = [(a["bbox"]["min"][i] + a["bbox"]["max"][i]) / 2 for i in range(3)]

    @property
    def count(self) -> int:
        return len(self.dims) + len(self.radii)

    def dim(self, a, b, at=None):
        if self.count < MAX_DIMS and math.dist(a, b) >= 1e-3:
            self.dims.append((a, b, at or [(a[i] + b[i]) / 2 for i in range(3)]))

    def radius(self, face_id: str):
        if self.count < MAX_DIMS:
            self.radii.append(next(f for f in self.a["all_faces"] if f.id == face_id))

    def outside(self, a, b, k: float = 0.06):
        """Ölçü yazısı için parçanın dışına doğru kaydırılmış konum."""
        m = [(a[i] + b[i]) / 2 for i in range(3)]
        d = norm([b[i] - a[i] for i in range(3)])
        o = [m[i] - self.mid[i] for i in range(3)]
        t = dot(o, d)
        o = norm([o[i] - t * d[i] for i in range(3)])
        return [m[i] + o[i] * k * self.diag for i in range(3)]

    # ---------------------------------------------------------------- parçalar
    def overall(self):
        lo, hi = self.a["bbox"]["min"], self.a["bbox"]["max"]
        # izometrik bakışta öne gelen köşeler
        for a, b in (([lo[0], hi[1], lo[2]], [hi[0], hi[1], lo[2]]), ([hi[0], lo[1], lo[2]], [hi[0], hi[1], lo[2]]),
                     ([hi[0], lo[1], lo[2]], [hi[0], lo[1], hi[2]])):
            self.dim(a, b, self.outside(a, b, 0.12))

    def face_mark(self, f: Item, letter: str):
        fr = self.a["frames"][f.id]
        w, h = fr["width"], fr["height"]
        H = min(0.3 * min(w, h), 0.12 * self.diag)
        if H < 0.012 * self.diag:
            return
        lift = 0.002 * self.diag
        base = [fr["corner"][i] + fr["normal"][i] * lift for i in range(3)]

        def at(x, y):
            return [base[i] + fr["right"][i] * x + fr["up"][i] * y for i in range(3)]

        W = H * (4 * len(letter) + 1.4 * (len(letter) - 1)) / 6
        u, v = self._clear_spot(f, fr, max(W, H))
        for ci, ch in enumerate(letter):
            for outline in stroke_outlines(ch):
                self.fills.append((0, [at(u - W / 2 + (x + 5.4 * ci) * H / 6, v - H / 2 + y * H / 6) for x, y in outline]))
        # sol-alt köşe işareti: hangi yönün "soldan", hangisinin "alttan" sayıldığı
        t = 0.012 * self.diag
        a, b = 0.22 * w, 0.22 * h
        if min(a, b) > 2 * t:
            self.fills.append((1, [at(x, y) for x, y in ((0, 0), (a, 0), (a, t), (t, t), (t, b), (0, b))]))

    def _clear_spot(self, f: Item, fr: dict, size: float) -> tuple[float, float]:
        """Harf için yüzeyin üzerinde, deliklere binmeyen, merkeze en yakın nokta."""
        w, h = fr["width"], fr["height"]
        circles = [(*frame_coords(fr, c), r) for c, r, fill in circles_on(f, self.a["edges"])
                   if fill >= 0.98 and not (2 * r >= max(w, h) - 0.02)]
        cand = sorted(((i / 10 * w, j / 10 * h) for i in range(2, 9) for j in range(2, 9)),
                      key=lambda p: math.hypot((p[0] - w / 2) / w, (p[1] - h / 2) / h))
        free = [p for p in cand if all(math.hypot(p[0] - cu, p[1] - cv) > r + 0.6 * size for cu, cv, r in circles)] or cand
        segs = self._outline_segments(f, fr)
        return next((p for p in free if point_in_outline(p, segs)), free[0])

    def _outline_segments(self, f: Item, fr: dict) -> list:
        segs = []
        for e in self.a["edges"]:
            i = e.info
            if f.id in i.get("faces", []) and i.get("start") and i.get("end") and math.dist(i["start"], i["end"]) > 1e-3:
                q = [frame_coords(fr, i[k]) for k in ("start", "mid", "end")]
                segs += [(q[0], q[1]), (q[1], q[2])]
        return segs

    def hole(self, h: dict):
        self.radius(h["face"])
        fr = self.a["frames"].get(h.get("on_face"))
        if fr:
            lift = [x * 0.001 * self.diag for x in fr["normal"]]
            c = [h["center"][i] + lift[i] for i in range(3)]
            self.dim([c[i] - fr["right"][i] * h["left"] for i in range(3)], c)
            self.dim([c[i] - fr["up"][i] * h["bottom"] for i in range(3)], c)
        a, b = h["_ends"]
        if b and not h.get("through"):
            self.dim(a, b)

    def begin(self):
        self.hb = self.part.HybridBodies.Add()
        self.hb.Name = SET_NAME

    def finish(self):
        ev = self.s.app.SystemService.Evaluate
        try:
            if self.fills:
                ev(_VB_FILLS, 0, "f", [self.doc, self.hb, [float(c) for _, q in self.fills for p in q for c in p],
                                       [len(q) for _, q in self.fills], [k for k, _ in self.fills]])
            self.n = int(ev(_VB_DIMS, 0, "f", [self.doc, self.hb, [float(c) for d in self.dims for p in d for c in p],
                                               [f.ref for f in self.radii], CST_PREFIX]))
        except pywintypes.com_error as exc:
            raise ToolError(f"Ölçüler gösterilemedi: {com_error_text(exc)}") from None


def show(s: CatiaSession, doc, part, body) -> dict:
    """Ölçüleri parçanın üzerinde gösterir; varsa eski gösterimi yeniler."""
    if s.app.ActiveDocument.Name != doc.Name:
        doc.Activate()
    clear(s, doc)
    in_work = None
    try:
        in_work = part.InWorkObject
    except pywintypes.com_error:
        pass
    a = analyze(s, doc, part, body)
    try:
        s.app.RefreshDisplay = False
    except pywintypes.com_error:
        pass
    try:
        d = _Drawer(s, doc, part, a)
        d.begin()
        d.overall()
        floors = {h["_floor"] for h in a["holes"] if h.get("_floor")}
        for f in sorted((f for f in a["faces"] if f.id not in floors),
                        key=lambda f: (len(a["letters"][f.id]), a["letters"][f.id]))[:MAX_LETTERS]:
            d.face_mark(f, a["letters"][f.id])
        for h in a["holes"]:
            d.hole(h)
        for b in a["bosses"]:
            d.radius(b["face"])
            if b["_ends"][1]:
                d.dim(*b["_ends"])
        seen = set()
        for r in a["rounds"]:
            if r3(r["radius"]) not in seen:
                seen.add(r3(r["radius"]))
                d.radius(r["face"])
        for x in a["linear"]:
            d.dim(x["a"], x["b"], d.outside(x["a"], x["b"]))
        d.finish()
        s.update(part)
    except Exception:
        clear(s, doc)
        raise
    finally:
        if in_work is not None:
            try:
                part.InWorkObject = in_work
            except pywintypes.com_error:
                pass
        try:
            s.app.RefreshDisplay = True
            avoid_square_view(s)
        except pywintypes.com_error:
            pass
    out = report(a)
    out["shown_dimensions"] = d.n
    if d.count >= MAX_DIMS:
        out["note"] = f"Parça çok ayrıntılı: ilk {MAX_DIMS} ölçü gösterildi."
    s.inspected = doc.Name
    return out


def avoid_square_view(s: CatiaSession) -> None:
    """R20 bu ölçüleri eksene TAM dik bakışta (üst, alt, ön…) çizmiyor; birkaç derece eğik bakışta çiziyor (ölçüldü).
    Bakış tam dikse fark edilmeyecek kadar eğilir."""
    viewer = s.app.ActiveWindow.ActiveViewer
    vp = viewer.Viewpoint3D
    try:
        d = list(s.vb_array(vp, "GetSightDirection", 3))
        up = list(s.vb_array(vp, "GetUpDirection", 3))
        if max(abs(x) for x in d) > 0.9995:
            side = cross(d, up)
            d = norm([d[i] - 0.09 * up[i] - 0.09 * side[i] for i in range(3)])
            k = dot(up, d)
            vp.PutSightDirection(tuple(d))
            vp.PutUpDirection(tuple(norm([up[i] - k * d[i] for i in range(3)])))
    except (ToolError, pywintypes.com_error):
        pass
    viewer.Update()


def clear(s: CatiaSession, doc) -> bool:
    """İnceleme ölçülerini kaldırır. Adlarından tanır; uygulama kapanıp açılsa da kalıntıyı bulur."""
    if s.inspected == doc.Name:
        s.inspected = None
    try:
        part = doc.Part
    except (pywintypes.com_error, AttributeError):
        return False
    removed = False
    cs = part.Constraints
    for i in range(cs.Count, 0, -1):
        try:
            if cs.Item(i).Name.startswith(CST_PREFIX):
                cs.Remove(i)
                removed = True
        except pywintypes.com_error:
            continue
    for i in range(part.HybridBodies.Count, 0, -1):
        hb = part.HybridBodies.Item(i)
        if hb.Name == SET_NAME:
            s.delete_objects(doc, [hb])
            removed = True
    return removed
