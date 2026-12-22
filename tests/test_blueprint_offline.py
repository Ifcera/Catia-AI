"""Blueprint siluet çıkarma — sentetik çizimle (CATIA gerekmez)."""
from __future__ import annotations

from PIL import Image, ImageDraw

from catia_aibot import blueprint as bp


def _side_drawing(path):
    """Yer çizgisi alt kenarda, gövde dikdörtgeni, iki teker dairesi (merkez x = 100 ve 300, r = 40)."""
    im = Image.new("RGB", (400, 160), "white")
    d = ImageDraw.Draw(im)
    d.rectangle([20, 40, 380, 120], outline="black", width=2)          # gövde, alt kenar (eşik) y = 120
    for cx in (100, 300):
        d.ellipse([cx - 40, 158 - 80, cx + 40, 158], outline="black", width=2)  # yere değiyor
    d.line([0, 159, 399, 159], fill="black", width=1)                  # yer
    im.save(path)


def test_side_silhouette_wheels_and_ground(tmp_path):
    p = tmp_path / "side.png"
    _side_drawing(p)
    assert bp.ground_row(p) == 159
    sil = bp.silhouette(bp.car_mask(p))
    f, r = bp.wheel_centers_x(sil)
    assert abs(f - 100) <= 1 and abs(r - 300) <= 1, (f, r)
    assert sil.top[200] in (39, 40, 41)                                  # gövde üstü
    assert sil.bottom[200] in (119, 120, 121)                            # tekerler arası: eşik, yer değil


def test_ground_line_kept_inflates_bottom(tmp_path):
    p = tmp_path / "side.png"
    _side_drawing(p)
    sil = bp.silhouette(bp.car_mask(p, drop_ground=False))
    assert sil.bottom[200] >= 158  # yer çizgisi silinmezse tekerlerin arası da araç sayılır (düzeltmenin nedeni)


def test_smooth_and_simplify():
    stair = [[x, float(x // 4)] for x in range(0, 41)]          # piksel basamağı: y ≈ x/4
    sm = bp.smooth(stair, 5)
    assert sm[0] == stair[0] and sm[-1] == stair[-1]
    simple = bp.simplify(sm, 0.6)
    assert len(simple) < 8                                        # neredeyse doğru → az nokta
    assert bp.simplify([[0, 0], [5, 3], [10, 0]], 1.0) == [[0, 0], [5, 3], [10, 0]]  # köşe korunur
