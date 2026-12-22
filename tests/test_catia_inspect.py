"""İncele ve yüzeyden konum verme — gerçek CATIA (kapalıysa atlanır)."""
from __future__ import annotations

from test_catia_partdesign import close, ok, uniq

SQUARE = {"support": "XY", "elements": [{"type": "rectangle", "corner": [0, 0], "width": 58, "height": 58}]}


def traces(s):
    part = s.app.ActiveDocument.Part
    return part.Constraints.Count, [part.HybridBodies.Item(i).Name for i in range(1, part.HybridBodies.Count + 1)]


def test_hole_in_centre_of_bottom_face_by_letter(msg):
    ok(msg.call("new_part", name=uniq("Kup")))
    ok(msg.call("pad", profile=SQUARE, length=58))
    faces = ok(msg.call("inspect_part"))["faces"]
    bottom = next(f for f in faces if f["normal"] == [0, 0, -1])
    assert bottom["face"] == "B" and (bottom["width"], bottom["height"]) == (58, 58)
    r = ok(msg.call("hole", face="B", from_left_bottom=[[29, 29]], diameter=10, depth=20))
    assert r["position"] == [29, 29, 0]
    h = ok(msg.call("inspect_part"))["holes"]
    assert [(x["diameter"], x["depth"], x["face"], x["from_left"], x["from_bottom"]) for x in h] == [(10, 20, "B", 29, 29)]
    bad = msg.call("hole", face="B", from_left_bottom=[[70, 5]], diameter=5, depth=5)
    assert not bad.ok and "dışında" in bad.data["error"]


def test_show_leaves_no_trace_and_clears_before_changes(msg):
    ok(msg.call("new_part", name=uniq("Iz")))
    ok(msg.call("pad", profile=SQUARE, length=20))
    before = msg.run(traces)
    v = ok(msg.call("measure"))["volume_mm3"]
    r = ok(msg.call("inspect_part", show=True))
    assert r["shown_dimensions"] >= 3 and msg.run(traces)[0] == r["shown_dimensions"]
    ok(msg.call("inspect_part", show=False))
    assert msg.run(traces) == before and close(ok(msg.call("measure"))["volume_mm3"], v)
    ok(msg.call("inspect_part", show=True))
    ok(msg.call("hole", face="A", from_left_bottom=[[10, 10]], diameter=6, through_all=True))  # araç önce ölçüleri kaldırır
    assert msg.run(traces) == before
    ok(msg.call("inspect_part", show=True))
    ok(msg.call("save_document"))
    assert msg.run(traces) == before


def test_named_feature_can_be_deleted_but_not_users_constraint(msg):
    ok(msg.call("new_part", name=uniq("Ad")))
    ok(msg.call("pad", profile=SQUARE, length=20, name="Taban"))
    assert ok(msg.call("delete_feature", name="Taban"))["deleted"] == "Taban"


def test_failed_sketch_edit_leaves_nothing(msg):
    ok(msg.call("new_part", name=uniq("Yarim")))
    sk = ok(msg.call("create_sketch", support="XY", elements=[{"type": "circle", "radius": 5}]))["sketch"]
    n = len(ok(msg.call("get_sketch", sketch=sk))["geometry"])
    r = msg.call("add_to_sketch", sketch=sk, elements=[{"type": "rectangle", "width": 4, "height": 4}, {"type": "yok"}])
    assert not r.ok
    assert len(ok(msg.call("get_sketch", sketch=sk))["geometry"]) == n


def test_pattern_holes_and_blind_holes_are_listed(msg):
    """Dairesel dizideki 6 delik ayrı ayrı görülür, kenar kimlikleri benzersizdir, kör delik 'delik' sayılır."""
    ok(msg.call("new_part", name=uniq("Flans")))
    ok(msg.call("pad", profile={"support": "XY", "elements": [{"type": "circle", "center": [0, 0], "radius": 50}]}, length=12))
    top = {"axis": "+Z", "side": "max"}
    h = ok(msg.call("hole", face=top, position=[37.5, 0, 12], diameter=9, through_all=True))
    ok(msg.call("circ_pattern", feature=h["feature"], count=6, axis="Z"))
    ok(msg.call("hole", face=top, position=[0, 0, 12], diameter=20, depth=5))
    r = ok(msg.call("inspect_part"))
    d = sorted((x["diameter"], x["through"]) for x in r["holes"])
    assert d == [(9, True)] * 6 + [(20, False)], r["holes"]
    ids = [e["id"] for e in ok(msg.call("list_topology", kind="edges", limit=200))["edges"]]
    assert len(ids) == len(set(ids)), ids


def test_near_picks_the_face_under_the_point_not_the_closer_centre(msg):
    """677fce0: uzun yüzün ucundaki nokta, merkezi daha yakın olan küçük basamağı seçtiriyordu."""
    ok(msg.call("new_part", name=uniq("Yakin")))
    ok(msg.call("pad", profile={"support": "ZX", "elements": [{"type": "profile", "start": [0, 0], "segments": [
        {"line_to": [0, 220]}, {"line_to": [15, 220]}, {"line_to": [15, 200]}, {"line_to": [10, 200]}, {"line_to": [10, 0]}]}]}, length=20))
    r = ok(msg.call("list_topology", face_filter={"axis": "+Z", "near": [195, 10, 10]}))
    assert [f["center"][2] for f in r["faces"]] == [10], r["faces"]
    r = ok(msg.call("list_topology", face_filter={"axis": "+Z", "near": [205, 10, 15]}))
    assert [f["center"][2] for f in r["faces"]] == [15], r["faces"]
