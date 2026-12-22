"""Tur sayısını azaltan birleşik kullanımlar — gerçek CATIA (kapalıysa atlanır)."""
from __future__ import annotations

import math
from pathlib import Path

from test_catia_partdesign import close, ok, uniq


def test_pad_with_inline_profile_and_expect(msg):
    ok(msg.call("new_part", name=uniq("Tek")))
    r = ok(msg.call("pad", profile={"support": "XY", "elements": [{"type": "rectangle", "width": 50, "height": 30}]},
                    length=10, expect={"volume_mm3": 15000, "bbox_size": [50, 30, 10]}))
    assert r["profile_sketch"]["fully_constrained"] and r["check"] == {"passed": True}
    bad = ok(msg.call("pocket", profile={"support": {"axis": "+Z", "side": "max"},
                                         "elements": [{"type": "circle", "radius": 5}]},
                      through_all=True, expect={"volume_mm3": 99999}))
    assert bad["check"]["passed"] is False and bad["check"]["failed"][0]["check"] == "volume_mm3"
    assert close(bad["volume_mm3"], 15000 - math.pi * 25 * 10)  # özellik yine de oluştu, geri alınmadı


def test_hole_positions_in_one_call(msg):
    ok(msg.call("new_part", name=uniq("Dort")))
    ok(msg.call("pad", profile={"support": "XY", "elements": [{"type": "rectangle", "width": 80, "height": 40}]}, length=8))
    pos = [[x, y, 8] for x in (-30, 30) for y in (-12, 12)]
    r = ok(msg.call("hole", face={"axis": "+Z", "side": "max"}, positions=pos, diameter=5, through_all=True,
                    expect={"volume_mm3": 80 * 40 * 8 - 4 * math.pi * 6.25 * 8}))
    assert len(r["features"]) == 4 and r["check"]["passed"], r


def test_shaft_inline_profile_and_save_export(msg):
    ok(msg.call("new_part", name=uniq("MilTek")))
    r = ok(msg.call("shaft", profile={"support": "ZX", "elements": [
        {"type": "axis", "start": [0, 0], "end": [30, 0]},
        {"type": "rectangle", "corner": [0, 0], "width": 30, "height": 5}]},
        expect={"volume_mm3": math.pi * 25 * 30, "tol_pct": 0.1}))
    assert r["check"]["passed"], r
    sv = ok(msg.call("save_document", export=["stl", "step"]))
    assert Path(sv["stl"]["path"]).exists() and sv["stl"]["triangles"] > 10
    assert Path(sv["step"]["path"]).exists()


def test_blind_hole_depth_and_thread(msg):
    """Kör delikte depth uygulanır (R20 AddNewHoleFromSketch argümanı yok sayıyordu, 10 mm kalıyordu);
    diş boyu delikten uzun/eşitse kısaltılır, ince hatveli büyük diş (M20x1.5) update geçer."""
    ok(msg.call("new_part", name=uniq("KorDelik")))
    ok(msg.call("pad", profile={"support": "XY", "elements": [{"type": "rectangle", "width": 80, "height": 40}]}, length=30))
    top = {"axis": "+Z", "side": "max"}
    r = ok(msg.call("hole", face=top, position=[-20, 0, 30], diameter=8, depth=14))
    assert close(r["volume_change_mm3"], -math.pi * 16 * 14, tol=0.03), r  # 10 mm olsaydı ~-503
    ok(msg.call("hole", face=top, position=[15, 0, 30], depth=14, thread={"size": "M20", "pitch": 1.5}))
    params = {p["name"].split("\\")[-1]: p["value"] for p in
              ok(msg.call("list_parameters", filter="Hole.2"))["parameters"]}
    assert params["Depth"] == "14mm" and params["Tap depth"].replace(",", ".") == "12.5mm", params


def test_gsd_wire_tools(msg, tmp_path):
    import json
    ok(msg.call("new_part", name=uniq("Tel")))
    a = ok(msg.call("spline_curve", points=[[0, 0, 0], [100, 0, 50], [200, 0, 0]], name="Yan", set="TK"))
    assert a["points"] == 3 and 220 < a["length_mm"] < 240, a
    ws = Path(msg.session.workspace)
    (ws / "tel_test.json").write_text(json.dumps({"c": {"ust": [[0, 0, 0], [100, 80, 0], [200, 0, 0]]}}), encoding="utf-8")
    b = ok(msg.call("spline_curve", source={"file": "tel_test.json", "key": "c.ust"}, name="Ust", set="TK"))
    m = ok(msg.call("spline_curve", source={"file": "tel_test.json", "key": "c.ust"}, mirror_y=True, name="UstSag", set="TK"))
    assert close(b["length_mm"], m["length_mm"]) and m["end"] == [200, 0, 0]
    c = ok(msg.call("circle_curve", center=[100, 0, 50], radius=30, axis="Y", set="TK"))
    assert close(c["length_mm"], 2 * math.pi * 30)
    k = ok(msg.call("combine_curves", a="Yan", b="Ust", name="Omuz", set="TK"))
    assert k["length_mm"] > b["length_mm"], k   # 3D eğri iki izdüşümünden de uzun


def test_section_family_to_loft_in_two_calls(msg):
    """Formülden kesit ailesi → desenle tüm spline'lar tek çağrıda → loft (yarım koni benzeri tünel)."""
    ok(msg.call("new_part", name=uniq("Kesit")))
    f = ok(msg.call("section_family", name="tunel", x_from=0, x_to=200, stations=4, file="kesit_test.json", full_width=True,
                    points=[["r*sin(a*0)", "r"], ["r*sin(a)", "r*cos(a)"], ["r*sin(2*a)", "r*cos(2*a)"], ["r", 0]],
                    vars={"r": "50", "a": "pi/6"}))
    assert f["points_per_section"] == 7
    c = ok(msg.call("spline_curve", source={"file": "kesit_test.json", "key": "curves3d.tunel_k*"}, set="TK"))
    assert c["count"] == 4 and c["curves"][0] == "tunel_k00", c
    lf = ok(msg.call("loft_surface", sections=["tunel_k*"], name="Tunel", set="TK"))
    assert lf["sections"] == 4 and close(lf["area_mm2"], math.pi * 50 * 200, 0.02), lf


def test_gsd_loft_symmetry_join_fill(msg):
    """İki yay kesitinden loft (yarım boru), simetri, birleştirme; uçlar fill ile kapanır."""
    ok(msg.call("new_part", name=uniq("Loft")))
    arc = lambda x: [[x, 0, 50], [x, 35.36, 35.36], [x, 50, 0]]  # noqa: E731 - çeyrek daire, r = 50
    for i, x in enumerate((0, 100, 200)):
        ok(msg.call("spline_curve", points=arc(x), name=f"k_{i}", set="TK"))
    lf = ok(msg.call("loft_surface", sections=["k_*"], name="Yarim", set="TK"))
    assert lf["sections"] == 3 and close(lf["area_mm2"], math.pi * 50 / 2 * 200, 0.02), lf
    ok(msg.call("symmetry", element="Yarim", plane="ZX", name="Diger", set="TK"))
    j = ok(msg.call("join_surfaces", elements=["Yarim", "Diger"], name="Boru", set="TK"))
    assert close(j["area_mm2"], 2 * lf["area_mm2"], 0.01), j
    ok(msg.call("symmetry", element="k_0", plane="ZX", name="k_0s", set="TK"))
    ok(msg.call("spline_curve", points=[[0, 50, 0], [0, -50, 0]], name="alt", set="TK"))
    f = ok(msg.call("fill_surface", boundaries=["k_0", "alt", "k_0s"], name="Kapak", set="TK"))
    assert close(f["area_mm2"], math.pi * 2500 / 2, 0.03), f   # yarım daire


def test_gsd_extrude_and_split(msg):
    """Doğruyu uzatıp düzlemsel yüzey; Z'ye uzatılmış çember (silindir) ile delik açılır, büyük taraf kalır."""
    ok(msg.call("new_part", name=uniq("Bol")))
    ok(msg.call("spline_curve", points=[[0, 0, 0], [100, 0, 0]], name="kenar", set="TK"))
    pl = ok(msg.call("extrude_surface", profile="kenar", direction="Y", length=200, name="Levha", set="TK"))
    assert close(pl["area_mm2"], 100 * 200, 0.001), pl
    ok(msg.call("circle_curve", center=[50, 100, 0], radius=20, axis="Z", name="c", set="TK"))
    ok(msg.call("extrude_surface", profile="c", direction="Z", length=50, length2=50, name="Silindir", set="TK"))
    sp = ok(msg.call("split_surface", element="Levha", cutter="Silindir", keep="larger", name="Delikli", set="TK"))
    assert close(sp["removed_mm2"], math.pi * 400, 0.01), sp
    sm = ok(msg.call("split_surface", element="Levha", cutter="Silindir", keep="smaller", name="Disk", set="TK"))
    assert close(sm["area_mm2"], math.pi * 400, 0.01), sm


def test_set_appearance_color_opacity_and_undo(msg):
    ok(msg.call("new_part", name=uniq("Gorunum")))
    ok(msg.call("spline_curve", points=[[0, 0, 0], [100, 0, 0]], name="k", set="TK"))
    ok(msg.call("extrude_surface", profile="k", direction="Y", length=100, name="Cam", set="TK"))
    ok(msg.call("set_appearance", elements=["Cam"], color=[95, 125, 150], opacity=0.35))

    def read(s):
        doc = s.app.ActiveDocument
        sel = doc.Selection
        sel.Clear()
        sel.Add(doc.Part.FindObjectByName("Cam"))
        out = (s.vb_outs(sel.VisProperties, "GetRealColor", 3), s.vb_outs(sel.VisProperties, "GetRealOpacity", 1))
        sel.Clear()
        return out

    col, op = msg.run(read)
    assert tuple(col) == (95, 125, 150) and op[0] == round(0.35 * 255), (col, op)


def test_material_undo_restores_previous(msg):
    from catia_aibot.tools.advanced import material_of

    def name(s):
        _, part = s.part_document(None)
        m = material_of(s, part, part.MainBody)
        return m.Name if m is not None else None

    ok(msg.call("new_part", name=uniq("Malz")))
    ok(msg.call("pad", profile={"support": "XY", "elements": [{"type": "rectangle", "center": [0, 0], "width": 20, "height": 20}]}, length=10))
    sp = msg.run(lambda s: s.journal.savepoint())
    ok(msg.call("apply_material", material="Steel"))
    sp2 = msg.run(lambda s: s.journal.savepoint())
    ok(msg.call("apply_material", material="Brass"))
    assert msg.run(name) == "Brass"
    msg.run(lambda s: s.journal.rollback_to(sp2))
    assert msg.run(name) == "Steel"
    msg.run(lambda s: s.journal.rollback_to(sp))
    assert msg.run(name) is None
