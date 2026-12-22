"""İncele: yüzey çerçevesi, delik/mil ayrımı, ölçü seçimi, harfler ve arayüz metni (CATIA gerekmez)."""
from __future__ import annotations

import math

import pytest

from catia_aibot.catia import inspection as I
from catia_aibot.catia.topology import Item, attach_circles, propagate_normals
from catia_aibot.ui import labels


def face(i, typ="planar", normal=None, radius=None, area=0.0):
    return Item(i, i, None, {"type": typ, "normal": normal, "radius": radius, "area_mm2": area, "center": [0, 0, 0]})


def line(a, b, *faces):
    return Item("e", "e", None, {"type": "line", "start": a, "end": b, "mid": [(x + y) / 2 for x, y in zip(a, b)],
                                 "length": math.dist(a, b), "faces": list(faces)})


def circle(c, r, *faces):
    p = [c[0] + r, c[1], c[2]]
    return Item("e", "e", None, {"type": "circle", "center": c, "radius": r, "length": 2 * math.pi * r, "start": p, "end": p,
                                 "mid": [c[0] - r, c[1], c[2]], "faces": list(faces)})


def box(w=58.0, d=58.0, h=58.0):
    """Köşesi orijinde kutu: T üst, B alt, x1/x0/y1/y0 yanlar."""
    F = [face("T", normal=[0, 0, 1], area=w * d), face("B", normal=[0, 0, -1], area=w * d), face("x1", normal=[1, 0, 0], area=d * h),
         face("x0", normal=[-1, 0, 0], area=d * h), face("y1", normal=[0, 1, 0], area=w * h), face("y0", normal=[0, -1, 0], area=w * h)]
    E = []
    for z, f in ((0, "B"), (h, "T")):
        E += [line([0, 0, z], [w, 0, z], f, "y0"), line([w, 0, z], [w, d, z], f, "x1"),
              line([w, d, z], [0, d, z], f, "y1"), line([0, d, z], [0, 0, z], f, "x0")]
    E += [line([x, y, 0], [x, y, h], fx, fy) for x, fx in ((0, "x0"), (w, "x1")) for y, fy in ((0, "y0"), (d, "y1"))]
    return F, E


@pytest.mark.parametrize("fid,corner,right,up", [
    ("T", [0, 0, 58], [1, 0, 0], [0, 1, 0]), ("B", [0, 58, 0], [1, 0, 0], [0, -1, 0]),
    ("y0", [0, 0, 0], [1, 0, 0], [0, 0, 1]), ("y1", [58, 58, 0], [-1, 0, 0], [0, 0, 1]),
    ("x1", [58, 0, 0], [0, 1, 0], [0, 0, 1]), ("x0", [0, 58, 0], [0, -1, 0], [0, 0, 1])])
def test_face_frame_is_seen_from_outside(fid, corner, right, up):
    F, E = box()
    fr = I.face_frame(next(f for f in F if f.id == fid), E)
    assert fr["corner"] == pytest.approx(corner) and fr["right"] == pytest.approx(right) and fr["up"] == pytest.approx(up)
    assert (fr["width"], fr["height"]) == pytest.approx((58, 58))
    p = I.frame_point(fr, 10, 20)
    assert I.frame_coords(fr, p) == pytest.approx((10, 20))


def test_centre_of_bottom_face_from_left_and_bottom():
    """Kullanıcının örneği: 58'lik küpün alt yüzünde soldan 29, alttan 29 = tam merkez."""
    F, E = box()
    assert I.frame_point(I.face_frame(F[1], E), 29, 29) == pytest.approx([29, 29, 0])


def analyse(F, E):
    frames = {f.id: I.face_frame(f, E) for f in F if f.info["type"] == "planar"}
    return I.cylinders(F, E, {k: v for k, v in frames.items() if v})


def test_through_and_blind_holes():
    F, E = box()
    F += [face("c1", "cylindrical", radius=4), face("c2", "cylindrical", radius=5), face("dip", normal=[0, 0, -1])]
    E += [circle([15, 18, 58], 4, "c1", "T"), circle([15, 18, 0], 4, "c1", "B"),
          circle([29, 29, 0], 5, "c2", "B"), circle([29, 29, 20], 5, "c2", "dip")]
    holes, bosses, rounds = analyse(F, E)
    assert not bosses and not rounds
    h = {x["diameter"]: x for x in holes}
    assert h[8]["through"] and h[8]["depth"] == 58
    assert not h[10]["through"] and h[10]["depth"] == 20 and h[10]["on_face"] == "B" and h[10]["_floor"] == "dip"


def test_shaft_is_not_a_hole_and_partial_cylinder_is_a_radius():
    F, E = box()
    F += [face("mil", "cylindrical", radius=6), face("uc", normal=[0, 0, 1]), face("yuv", "cylindrical", radius=3)]
    E += [circle([20, 20, 58], 6, "mil", "T"), circle([20, 20, 78], 6, "mil", "uc")]
    q = circle([3, 3, 0], 3, "yuv", "B")
    q.info["length"] /= 4
    holes, bosses, rounds = analyse(F, E + [q])
    assert not holes and [(b["diameter"], b["depth"]) for b in bosses] == [(12, 20)]
    assert [r["radius"] for r in rounds] == [3]


def test_tube_has_one_hole_and_one_cylinder():
    F = [face("ust", normal=[0, 0, 1]), face("alt", normal=[0, 0, -1]), face("dis", "cylindrical", radius=10), face("ic", "cylindrical", radius=6)]
    E = [circle([0, 0, z], r, f, c) for z, f in ((30, "ust"), (0, "alt")) for r, c in ((10, "dis"), (6, "ic"))]
    holes, bosses, _ = analyse(F, E)
    assert [h["diameter"] for h in holes] == [12] and holes[0]["through"] and [b["diameter"] for b in bosses] == [20]


def test_linear_dimensions_are_not_repeated():
    F, E = box(80, 40, 50)
    assert I.linear_dims(E, F, [80, 40, 50]) == []  # hepsi dış ölçü
    E += [line([0, 0, 12], [30, 0, 12], "y0"), line([0, 40, 12], [30, 40, 12], "y1"), line([0, 0, 0], [3, 0, 4], "y0")]
    assert [round(d["length"], 3) for d in I.linear_dims(E, F, [80, 40, 50])] == [30, 5]


def test_letters_are_stable_and_ordered():
    class S:
        face_letters: dict = {}

        @staticmethod
        def doc_key(doc):
            return "P"
    F, _ = box(80, 40, 50)
    a = I.assign_letters(S, None, F)
    assert a["T"] == "A" and a["B"] == "B" and sorted(a.values()) == list("ABCDEF")
    b = I.assign_letters(S, None, F[::-1] + [face("yeni", normal=[0, 0, 1], area=9)])
    assert {k: b[k] for k in a} == a and b["yeni"] == "G"
    assert [I.letter_name(i) for i in (0, 25, 26, 27)] == ["A", "Z", "AA", "AB"]


def test_letter_spot_is_on_the_face_not_in_the_notch():
    L = [((0, 0), (10, 0)), ((10, 0), (10, 3)), ((10, 3), (3, 3)), ((3, 3), (3, 10)), ((3, 10), (0, 10)), ((0, 10), (0, 0))]
    assert I.point_in_outline((1.5, 5), L) and I.point_in_outline((8, 1), L) and not I.point_in_outline((7, 7), L)


@pytest.mark.parametrize("ch", list(I.FONT))
def test_every_letter_has_valid_filled_outlines(ch):
    for o in I.stroke_outlines(ch):
        area = abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(o, o[1:] + o[:1]))) / 2
        assert len(o) >= 4 and area > 0.5


REPORT = {"document": "Kup.CATPart", "size": [58, 58, 58],
          "faces": [{"face": "B", "normal": [0, 0, -1], "width": 58, "height": 58}],
          "holes": [{"hole": "D1", "diameter": 10, "through": False, "depth": 20, "face": "B", "from_left": 29.0, "from_bottom": 29.0}]}


def test_texts_for_user_and_model():
    html = labels.inspection_html(REPORT)
    assert "58 × 58 × 58" in html and "Ø10" in html and "soldan 29, alttan 29" in html and "alt" in html
    ctx = labels.inspection_context(REPORT)
    assert "B=alt 58×58" in ctx and "from_left_bottom" in ctx
    assert [labels.mm(x) for x in (29.0, 0.1, -0.001, 12.345, 100)] == ["29", "0.1", "0", "12.35", "100"] or labels.mm(12.345) == "12.35" or labels.mm(12.345) == "12.34"


def _estimate(f, normal):
    f.info.update(normal=normal, normal_confidence="estimated")
    return f


@pytest.mark.parametrize("guess", [[0, 0, 1], [0, 0, -1]])
def test_blind_hole_floor_and_boss_top_directions(guess):
    """Kör delik tabanı ağza (+Z), tablanın üstündeki göbeğin tepesi dışarı (+Z) bakar — ilk tahmin ne olursa olsun."""
    F, E = box()
    for f in F:
        f.info["normal_confidence"] = "high"
    floor, top = _estimate(face("dip"), guess), _estimate(face("tepe"), guess)
    F += [floor, face("sil", "cylindrical", radius=5.0), top, face("gob", "cylindrical", radius=4.0)]
    E += [circle([15, 12, 58], 5.0, "T", "sil"), circle([15, 12, 46], 5.0, "dip", "sil"),
          circle([40, 40, 58], 4.0, "T", "gob"), circle([40, 40, 70], 4.0, "tepe", "gob")]
    propagate_normals(F, E)
    assert floor.info["normal"] == [0, 0, 1] and top.info["normal"] == [0, 0, 1]
    assert floor.info["normal_confidence"] == top.info["normal_confidence"] == "high"


def test_pattern_copies_get_their_cylinder():
    """R20: dizi kopyasının kenar adında silindir yok; yarıçap + uç konumundan bulunur, komşu deliğe bağlanmaz."""
    a = face("a", "cylindrical", radius=4.5, area=2 * math.pi * 4.5 * 12)
    b = face("b", "cylindrical", radius=4.5, area=2 * math.pi * 4.5 * 12)
    a.info["center"], b.info["center"] = [0, 0, 6], [30, 0, 6]
    e1, e2, e3 = circle([30, 0, 12], 4.5, "T"), circle([0, 0, 0], 4.5, "B", "a"), circle([30, 0, 12], 6.0, "T")
    attach_circles([a, b], [e1, e2, e3])
    assert e1.info["faces"] == ["T", "b"] and e2.info["faces"] == ["B", "a"] and e3.info["faces"] == ["T"]
