"""Teknik resim, basamaklı parçada yüzey yönü ve ardışık delikler — gerçek CATIA (kapalıysa atlanır)."""
from __future__ import annotations

import math
from pathlib import Path

from test_catia_partdesign import close, ok, uniq

L_PROFILE = {"support": "ZX", "elements": [{"type": "profile", "start": [0, 0], "segments": [
    {"line_to": [0, 80]}, {"line_to": [12, 80]}, {"line_to": [12, 20]}, {"line_to": [50, 20]}, {"line_to": [50, 0]}]}]}


def test_step_faces_blind_hole_after_through_hole_and_drawing(msg):
    ok(msg.call("new_part", name=uniq("Braket")))
    ok(msg.call("pad", profile=L_PROFILE, length=40))
    normals = {tuple(f["normal"]) + (f["center"][2],) for f in ok(msg.call("inspect_part"))["faces"]}
    assert (0, 0, 1, 12) in normals and (1, 0, 0, 31) in normals  # basamağın üstü +Z, dik iç yüz +X
    step = {"axis": "+Z", "side": "min"}
    r = ok(msg.call("hole", face=step, positions=[[60, 10, 12], [60, 30, 12]], diameter=9, through_all=True))
    assert close(r["volume_change_mm3"], -2 * math.pi * 20.25 * 12)
    # R20 yeni deliğe öncekinin "sonuna kadar" ayarını kopyalıyordu: kör delik hata veriyordu
    r = ok(msg.call("hole", face={"axis": "-X", "side": "min"}, position=[0, 20, 35], diameter=12, depth=15))
    assert close(r["volume_change_mm3"], -math.pi * 36 * 15, 0.03)
    r = ok(msg.call("hole", face={"axis": "+Y", "side": "max"}, position=[10, 40, 25], depth=12, thread={"size": "M6"}))
    r = ok(msg.call("hole", face={"axis": "-Y", "side": "min"}, position=[10, 0, 8], diameter=4, depth=6))
    pars = {p["name"].rsplit("\\", 1)[-1] for p in ok(msg.call("list_parameters", filter=r["feature"]))["parameters"]}
    assert "Diameter" in pars
    d = ok(msg.call("create_drawing"))
    assert Path(d["pdf"]).stat().st_size > 5000 and Path(d["path"]).exists() and d["holes"] == 5 and d["dimensions"] >= 12
