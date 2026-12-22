"""Blueprint araçları, güvenli ifadeler ve spline deseni (CATIA gerekmez)."""
from __future__ import annotations

import json
import math

import pytest
from PIL import Image, ImageDraw

from catia_aibot.catia.errors import ToolError
from catia_aibot.catia.session import CatiaSession
from catia_aibot.expr import ExprError, evaluate
from catia_aibot.tools import REGISTRY
from catia_aibot.tools import blueprint_tools as B
from catia_aibot.tools.surfaces import _load_points


class FakeSession:
    """resolve_path için yeterli oturum; CATIA'ya bağlanmaz."""
    inspected = None
    resolve_path = CatiaSession.resolve_path

    def __init__(self, ws):
        self.workspace = ws.resolve()


@pytest.fixture
def s(tmp_path):
    return FakeSession(tmp_path)


def call(s, tool, /, **kw):
    return REGISTRY.call(s, tool, kw)


@pytest.fixture
def car(tmp_path):
    side = Image.new("RGB", (400, 160), "white")
    d = ImageDraw.Draw(side)
    d.rectangle([20, 40, 380, 120], outline="black", width=2)
    for cx in (100, 300):
        d.ellipse([cx - 40, 78, cx + 40, 158], outline="black", width=2)
    d.line([0, 159, 399, 159], fill="black", width=1)
    side.save(tmp_path / "yan.png")
    top = Image.new("RGB", (400, 200), "white")
    ImageDraw.Draw(top).rectangle([20, 30, 380, 170], outline="black", width=2)
    top.save(tmp_path / "ust.png")


def test_contours_zoom_and_sections_from_drawing(s, car, tmp_path):
    r = call(s, "blueprint_contours", side="yan.png", top="ust.png", wheelbase=2000)
    assert r.ok, r.data
    d = r.data
    assert d["scale_mm_per_px"] == pytest.approx(10, rel=0.02) and d["measured"]["length"] == pytest.approx(3610, abs=50)
    assert d["measured"]["width_no_mirrors"] == pytest.approx(1400, abs=40) and len(r.images) == 2
    z = call(s, "blueprint_zoom", view="side", x_range=[-300, 300], v_range=[0, 800], grid_mm=100)
    assert z.ok and z.images[0].exists(), z.data
    assert not call(s, "blueprint_zoom", view="side", x_range=[0, 3000], grid_mm=1).ok   # okunmaz ızgara
    f = call(s, "section_family", name="tavan", x_from=0, x_to=2000, stations=5, contours=d["file"],
             points=[[0, "H"], ["W/2", "H - 20"], ["W", "B"]], full_width=True, guides=[2])
    assert f.ok, f.data
    assert f.data["count"] == 5 and f.data["points_per_section"] == 5 and f.data["guides"] == ["curves3d.tavan_kilavuz2"]
    assert f.data["y_range"][1] == -f.data["y_range"][0] == pytest.approx(700, abs=20)
    assert f.data["z_range"][1] == pytest.approx(1190, abs=30)


def test_missing_scale_and_bad_image_are_explained(s, car, tmp_path):
    assert "wheelbase" in call(s, "blueprint_contours", side="yan.png", top="ust.png").data["error"]
    Image.new("RGB", (200, 100), "white").save(tmp_path / "bos.png")
    r = call(s, "blueprint_contours", side="bos.png", top="ust.png", wheelbase=2000)
    assert not r.ok and "Siluet" in r.data["error"] and "trace" not in r.data


def test_zoom_never_reads_outside_workspace(s, car, tmp_path):
    ok = call(s, "blueprint_contours", side="yan.png", top="ust.png", wheelbase=2000)
    p = tmp_path / ok.data["file"]
    d = json.loads(p.read_text(encoding="utf-8"))
    d["sources"]["side"] = str(tmp_path.parent / "gizli.png")
    p.write_text(json.dumps(d), encoding="utf-8")
    assert "dışında" in call(s, "blueprint_zoom", view="side", x_range=[0, 100]).data["error"]


def test_save_curves_merges_and_extends(s, tmp_path):
    a = call(s, "save_curves", curves={"bel": [[0, 0, 900], [1000, 0, 950]]},
             plan_lines={"kaput": {"points": [[0, 500], [100, 500]], "extend": [50, 80]},
                         "cowl": {"points": [[740, 0], [800, 550]], "extend": [30, 100], "mirror_full": True}},
             cut_planes={"kapi_on": 860})
    assert a.ok, a.data
    call(s, "save_curves", curves={"ek": [[0, 0, 0], [1, 1, 1]]})
    c = json.loads((tmp_path / B.DEFAULT_CURVES).read_text(encoding="utf-8"))["curves3d"]
    assert set(c) == {"bel", "kaput", "cowl", "kapi_on", "ek"}
    assert c["kaput"][0] == [-50, 500, 0] and c["kaput"][-1] == [180, 500, 0]
    ys = [p[1] for p in c["cowl"]]
    assert ys == sorted(ys) and ys.count(0) == 1 and ys[-1] == -ys[0] > 640
    assert not call(s, "save_curves", curves={"a.b": [[0, 0, 0], [1, 1, 1]]}).ok       # '.' anahtar yolunu bozar
    assert not call(s, "save_curves", curves={"a": [[0, 0, 0], [0, 0, 0]]}).ok
    assert not call(s, "save_curves").ok


def test_section_family_formulas_and_replacement(s, tmp_path):
    kw = dict(name="kaput", x_from=0, x_to=100, points=[[0, "kot"], ["en(x)", "kot - 10*t"]],
              lines={"en": [[0, 50], [100, 70]]}, vars={"taban": 100, "kot": "taban + 20*sin(radians(90*t))"})
    r = call(s, "section_family", stations=5, **kw)
    assert r.ok and r.data["last"] == [[100, 0, 120], [100, 70, 110]] and r.data["middle"][1][1] == 60, r.data
    call(s, "section_family", stations=3, **kw)  # daha az istasyon: eski k03, k04 kalmamalı
    c = json.loads((tmp_path / B.DEFAULT_CURVES).read_text(encoding="utf-8"))["curves3d"]
    assert sorted(c) == ["kaput_k00", "kaput_k01", "kaput_k02"]
    assert list(_load_points(s, {"file": B.DEFAULT_CURVES, "key": "curves3d.kaput_k*"})) == sorted(c)
    with pytest.raises(ToolError):
        _load_points(s, {"file": B.DEFAULT_CURVES, "key": "curves3d.yok*"})
    xs = [v[0][0] for v in B.build_sections("a", 0, 100, 5, [[0, 0], [1, 1]], "cosine").values()]
    assert xs == pytest.approx([0, 14.64, 50, 85.36, 100], abs=0.01)


@pytest.mark.parametrize("over, text", [
    ({"points": [[0, "H"], [1, 1]]}, "H"),                    # contours verilmedi
    ({"vars": {"x": 5}}, "ayrılmış"),
    ({"points": [[0, "5/t"], [1, 1]]}, "x = 0.0"),            # hangi istasyonda bozulduğu söylenir
    ({"points": [["t", 0], [0, 0]]}, "üst üste"),
    ({"guides": [7]}, "guides"),
    ({"full_width": True, "points": [[-5, 0], [5, 0]]}, "y ≥ 0"),
])
def test_section_family_errors_are_readable(s, over, text):
    kw = {"name": "a", "x_from": 0, "x_to": 10, "stations": 3, "points": [[0, 0], [1, 1]], **over}
    r = call(s, "section_family", **kw)
    assert not r.ok and text in r.data["error"] and "trace" not in r.data, r.data


def test_expressions_are_safe():
    assert evaluate("lerp(0, 10, smoothstep(0, 1, 0.5)) + max(1, 2)**2", {}) == 9
    assert evaluate("1 if x > 3 else 2", {"x": 4}) == 1 and evaluate("sin(pi/2)", {}) == pytest.approx(math.sin(math.pi / 2))
    for bad in ("__import__('os')", "x.__class__", "[1][0]", "(lambda: 1)()", "9**9**9**9", "1/0", "sqrt(-1)", "f'{1}'", "min", "'a'*9"):
        with pytest.raises(ExprError):
            evaluate(bad, {"x": 1})
