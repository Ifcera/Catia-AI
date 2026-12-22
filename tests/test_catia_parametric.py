"""Parametre + formül, kütüphane ve var olan feature'ı düzenleme — gerçek CATIA (kapalıysa atlanır)."""
from __future__ import annotations

import math

from test_catia_partdesign import close, ok, uniq


def parametric_plate(t, name):
    """Boy x En x Kalinlik plaka, ortasında Cap delik; hepsi parametreye bağlı."""
    ok(t.call("new_part", name=name))
    r = ok(t.call("pad", profile={"support": "XY", "elements": [{"type": "rectangle", "width": 60, "height": 30}]}, length=10))
    sk, dims = r["profile_sketch"]["sketch"], r["profile_sketch"]["dimensions"]
    w = next(k for k, v in dims.items() if v == 60)
    h = next(k for k, v in dims.items() if v == 30)
    ok(t.call("hole", face={"axis": "+Z", "side": "max"}, position=[0, 0, 10], diameter=8, through_all=True))
    ok(t.call("define_parameters", parameters={"Boy": 60, "En": 30, "Kalinlik": 10, "Cap": 8}))
    ln = ok(t.call("link_parameters", links=[
        {"target": f"{sk}\\{w}", "formula": "Boy"}, {"target": f"{sk}\\{h}", "formula": "Boy/2"},
        {"target": "Pad.1\\FirstLimit\\Length", "formula": "Kalinlik"}, {"target": "Hole.1\\Diameter", "formula": "Cap"}]))
    assert not any(x["changed"] for x in ln["linked"]), ln


def volume(boy, kal, cap):
    return boy * boy / 2 * kal - math.pi * cap * cap / 4 * kal


def test_parameters_drive_geometry_and_undo(msg):
    parametric_plate(msg, uniq("Plaka"))
    ok(msg.call("define_parameters", parameters={"Boy": 100, "Kalinlik": 12}))
    assert close(ok(msg.call("measure"))["volume_mm3"], volume(100, 12, 8), 1e-4)
    r = msg.call("edit_feature", feature="Pad.1", changes={"length": 5})
    assert not r.ok and "formüle bağlı" in r.data["error"]
    r = msg.call("set_parameter", name="Pad.1\\FirstLimit\\Length", value=5)
    assert not r.ok and "formüle bağlı" in r.data["error"]
    bad = msg.call("link_parameters", links=[{"target": "Pad.1\\SecondLimit\\Length", "formula": "OlmayanParametre * 2"}])
    assert not bad.ok
    assert close(ok(msg.call("measure"))["volume_mm3"], volume(100, 12, 8), 1e-4)


def test_library_makes_new_part_and_leaves_template(msg):
    name = uniq("Sablon")
    parametric_plate(msg, name)
    r = msg.call("save_to_library", name="Delikli plaka")
    assert not r.ok and "kaydedilmemiş" in r.data["error"]
    ok(msg.call("save_document"))
    e = ok(msg.call("save_to_library", name="Delikli plaka", description="Ortası delikli plaka"))
    assert set(e["parameters"]) == {"Boy", "En", "Kalinlik", "Cap"}
    active = ok(msg.call("list_documents"))["active"]
    assert active == f"{name}.CATPart"  # açık belge aynı kaldı
    lst = ok(msg.call("list_library"))["entries"]
    assert [x["name"] for x in lst] == ["Delikli plaka"] and lst[0]["parameters"]["Boy"]["value"] == 60
    for boy, cap in ((80, 10), (120, 20)):
        n = ok(msg.call("create_from_library", name="Delikli plaka", part_name=uniq("Yeni"), parameters={"Boy": boy, "Cap": cap}))
        assert close(n["volume_mm3"], volume(boy, 10, cap), 1e-4), n
    bad = msg.call("create_from_library", name="Delikli plaka", part_name=uniq("Kotu"), parameters={"Yok": 1})
    assert not bad.ok and "Yok" in bad.data["error"]
    assert ok(msg.call("list_library"))["entries"][0]["parameters"]["Boy"]["value"] == 60


def users_own_part(s, name):
    """Asistan araçları olmadan, kullanıcının elle yapacağı gibi bir parça (asistanın kaydı yok)."""
    doc = s.app.Documents.Add("Part")
    doc.Product.PartNumber = name
    part = doc.Part
    sk = part.MainBody.Sketches.Add(part.OriginElements.PlaneXY)
    f = sk.OpenEdition()
    p = [(0, 0), (50, 0), (50, 40), (0, 40)]
    pts = [f.CreatePoint(*map(float, q)) for q in p]
    for i in range(4):
        ln = f.CreateLine(*map(float, p[i]), *map(float, p[(i + 1) % 4]))
        ln.StartPoint, ln.EndPoint = pts[i], pts[(i + 1) % 4]
    sk.CloseEdition()
    part.InWorkObject = part.MainBody
    part.ShapeFactory.AddNewPad(sk, 20.0)
    part.Update()
    s.journal.record("kullanıcı parçasını kapat", lambda: doc.Close())
    return doc.Name


def test_edit_a_part_the_assistant_did_not_make(msg):
    doc = msg.run(users_own_part, uniq("Elle"))
    v = ok(msg.call("edit_feature", feature="Pad.1"))["values"]
    assert v["length"] == 20
    r = ok(msg.call("edit_feature", feature="Pad.1", changes={"length": 35}, expect={"bbox_size": [50, 40, 35]}))
    assert r["old"] == {"length": 20} and close(r["volume_mm3"], 50 * 40 * 35) and r["check"]["passed"]
    ok(msg.call("inspect_part"))  # yüzeylere harf verir
    ok(msg.call("hole", face="A", from_left_bottom=[[10, 10]], diameter=6, depth=12))
    r = ok(msg.call("edit_feature", feature="Hole.1", changes={"diameter": 9, "depth": 15}))
    assert close(r["volume_change_mm3"], -(math.pi * 20.25 * 15 - math.pi * 9 * 12), 0.01), r
    assert not msg.call("delete_feature", name="Pad.1").ok       # kullanıcının feature'ı silinemez
    assert not msg.call("close_document", document=doc, discard_changes=True).ok  # kaydedilmemiş belgesi kapatılamaz
    ok(msg.call("fillet", edges={"parallel_to": "Z"}, radius=3))
    r = msg.call("edit_feature", feature="EdgeFillet.1", changes={"radius": 60})
    assert not r.ok and close(ok(msg.call("edit_feature", feature="EdgeFillet.1"))["values"]["radius"], 3)
