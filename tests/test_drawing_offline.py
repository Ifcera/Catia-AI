"""Teknik resim yerleşimi, ölçü seçimi ve basamaklı parçada yüzey yönleri (CATIA gerekmez)."""
from __future__ import annotations

import itertools

import pytest

from catia_aibot.catia.topology import propagate_normals
from catia_aibot.tools import drawing as D
from test_inspection_offline import face, line


@pytest.mark.parametrize("size", [(80, 40, 50), (10, 8, 5), (300, 200, 20), (1200, 400, 900), (4, 4, 30), (58, 58, 58)])
@pytest.mark.parametrize("n", [0, 3])
def test_views_fit_on_sheet_and_do_not_overlap(size, n):
    st = {v: dict.fromkeys(("above", "below", "left", "right"), n) for v in D.VIEWS}
    lay = D.layout(size, None, st)
    X, Y, Z = (c * lay["scale"] for c in size)
    boxes = {"front": (X, Z), "top": (X, Y), "left": (Y, Z)}
    pad = D.STEP * n
    rect = {k: (lay[k][0] - w / 2 - pad, lay[k][1] - h / 2 - pad, lay[k][0] + w / 2 + pad, lay[k][1] + h / 2 + pad)
            for k, (w, h) in boxes.items()}
    for a in rect.values():
        assert a[0] >= 7 and a[1] >= 7 and a[2] <= lay["width"] and a[3] <= lay["height"], (lay, rect)
    for a, b in itertools.combinations(rect.values(), 2):
        assert a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1], (lay, rect)


def test_scale_text():
    assert [D.scale_text(k) for k in (2, 1, 0.5, 0.05)] == ["2:1", "1:1", "1:2", "1:20"]


def test_repeated_hole_positions_are_dimensioned_once():
    fr = {"normal": [0, 0, 1]}
    a = {"bbox": {"min": [0, 0, 0], "max": [80, 40, 10]}, "linear": [], "frames": {"T": fr},
         "holes": [{"diameter": 9, "center": [60, y, 10], "on_face": "T", "through": True} for y in (10, 30)]}
    v = D.view_dims(a, "top", 1.0)
    assert v["stacks"] == {"above": 1, "right": 2, "below": 0, "left": 1} and len(v["circles"]) == 1 and len(v["labels"]) == 2
    assert D.view_dims(a, "front", 1.0)["circles"] == []


def test_step_face_normals_are_corrected():
    """L braket: basamağın üstü ve dik iç yüzü, merkez tahminiyle ters çıkıyordu (z = 12'de -Z, x = 20'de -X)."""
    P = [(0, 0), (80, 0), (80, 12), (20, 12), (20, 50), (0, 50)]  # (x, z) profili, y 0..40
    N = [(0, -1), (1, 0), (0, 1), (1, 0), (0, 1), (-1, 0)]
    F, E = [], []
    for i, ((x, z), n) in enumerate(zip(P, N)):
        f = face(f"S{i}", normal=[float(n[0]), 0.0, float(n[1])])
        f.info["normal_confidence"] = "high"
        if i in (2, 3):  # yanlış tahmin
            f.info["normal"] = [-c for c in f.info["normal"]]
            f.info["normal_confidence"] = "estimated"
        F.append(f)
    for fid, y, ny in (("Y0", 0, -1), ("Y1", 40, 1)):
        f = face(fid, normal=[0, ny, 0])
        f.info["normal_confidence"] = "high"
        F.append(f)
    for i in range(6):
        (x1, z1), (x2, z2) = P[i], P[(i + 1) % 6]
        for fid, y in (("Y0", 0), ("Y1", 40)):
            E.append(line([x1, y, z1], [x2, y, z2], f"S{i}", fid))
        E.append(line([x2, 0, z2], [x2, 40, z2], f"S{i}", f"S{(i + 1) % 6}"))
    propagate_normals(F, E)
    for f, n in zip(F, N):
        assert f.info["normal"] == pytest.approx([n[0], 0, n[1]]) and f.info["normal_confidence"] == "high"
