"""Sınav seti: asistana verilecek görevler, geometri denetleyicileri ve her görevin örnek çözümü.

Örnek çözümler yapay zekâ kullanmadan yalnız araç katmanını çağırır. İki işe yararlar: denetleyicilerin doğru
çalıştığını kanıtlamak (yanlış puan verilmesin) ve başka bir CATIA sürümünde hangi işlevlerin çalıştığını görmek
(scripts/compat_check.py). Denetleyiciler parçanın nerede ve hangi yönde durduğuna değil, biçimine bakar.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

PI = math.pi
TOP = {"axis": "+Z", "side": "max"}


class Failed(Exception):
    """Örnek çözüm ya da hazırlık sırasında araç hatası."""


def ok(r) -> dict:
    if not r.ok:
        raise Failed(f"{r.data.get('error')} ({r.data.get('hint') or '-'})")
    return r.data


def rect(w, h, x=0.0, y=0.0, support="XY"):
    return {"support": support, "elements": [{"type": "rectangle", "center": [x, y], "width": w, "height": h}]}


def circle(d, support="XY"):
    return {"support": support, "elements": [{"type": "circle", "center": [0, 0], "radius": d / 2}]}


@dataclass
class Task:
    id: str
    title: str
    prompt: str
    reference: Callable  # (T) -> None: araçlarla örnek çözüm
    volume: float | None = None
    size: tuple | None = None          # sıralanmış karşılaştırılır (yön serbest)
    holes: dict = field(default_factory=dict)  # {çap: adet}
    tol_pct: float = 0.5
    setup: Callable | None = None      # (T) -> None: mesajdan önce hazırlanan parça
    extra: Callable | None = None      # (T, ws) -> hata listesi
    kind: str = "part"                 # part | product | drawing


# ------------------------------------------------------------------ örnek çözümler
def _new(T, name):
    ok(T.call("new_part", name=name))


def r_cube(T):
    _new(T, "Kup")
    ok(T.call("pad", profile=rect(58, 58), length=58))
    ok(T.call("hole", face=TOP, position=[0, 0, 58], diameter=10, through_all=True))


def r_plate(T, name="Plaka", t=10.0, d=8.0):
    _new(T, name)
    ok(T.call("pad", profile=rect(100, 60), length=t))
    ok(T.call("hole", face=TOP, positions=[[x, y, t] for x in (-40, 40) for y in (-20, 20)], diameter=d, through_all=True))


def r_bracket(T):
    _new(T, "Braket")
    ok(T.call("pad", profile={"support": "ZX", "elements": [{"type": "profile", "start": [0, 0], "segments": [
        {"line_to": [0, 80]}, {"line_to": [12, 80]}, {"line_to": [12, 20]}, {"line_to": [50, 20]}, {"line_to": [50, 0]}]}]}, length=40))
    ok(T.call("hole", face={"axis": "+Z", "side": "min"}, positions=[[60, 10, 12], [60, 30, 12]], diameter=9, through_all=True))


def r_flange(T):
    _new(T, "Flans")
    ok(T.call("pad", profile=circle(100), length=12))
    ok(T.call("hole", face=TOP, position=[0, 0, 12], diameter=30, through_all=True))
    h = ok(T.call("hole", face=TOP, position=[37.5, 0, 12], diameter=9, through_all=True))
    ok(T.call("circ_pattern", feature=h["feature"], count=6, axis="Z"))


def r_shaft(T):
    _new(T, "Mil")
    ok(T.call("shaft", profile={"support": "ZX", "elements": [
        {"type": "axis", "start": [0, 0], "end": [70, 0]},
        {"type": "profile", "start": [0, 0], "segments": [{"line_to": [0, 15]}, {"line_to": [40, 15]}, {"line_to": [40, 10]},
                                                          {"line_to": [70, 10]}, {"line_to": [70, 0]}]}]}))


def r_box(T):
    _new(T, "Kutu")
    ok(T.call("pad", profile=rect(80, 50), length=30))
    ok(T.call("pocket", profile=rect(74, 44, support=TOP), depth=27))


def r_rounded(T):
    _new(T, "Yuvarlak")
    ok(T.call("pad", profile=rect(80, 50), length=8))
    ok(T.call("fillet", edges={"parallel_to": "Z"}, radius=10))


def r_spring(T):
    _new(T, "Yay")
    ok(T.call("spring", wire_diameter=2, mean_diameter=16, free_length=40, active_coils=8))


def r_thread(T):
    _new(T, "Disli")
    ok(T.call("pad", profile=rect(30, 30), length=15))
    ok(T.call("hole", face=TOP, position=[0, 0, 15], through_all=True, thread={"size": "M6"}))


def r_blind(T):
    _new(T, "Kor")
    ok(T.call("pad", profile=rect(60, 40), length=20))
    ok(T.call("inspect_part"))
    ok(T.call("hole", face=TOP, from_left_bottom=[[15, 12]], diameter=10, depth=12))


def r_params(T):
    _new(T, "Olculu")
    sk = ok(T.call("pad", profile=rect(80, 40), length=10))
    ok(T.call("define_parameters", parameters={"Boy": 80, "En": 40, "Kalinlik": 10}))
    sk = {**sk, **sk["profile_sketch"]}
    dims = sk["dimensions"]
    w = next(k for k, v in dims.items() if abs(v - 80) < 1e-6)
    h = next(k for k, v in dims.items() if abs(v - 40) < 1e-6)
    base = f"{sk['sketch']}\\"
    ok(T.call("link_parameters", links=[{"target": base + w, "formula": "Boy"}, {"target": base + h, "formula": "En"},
                                        {"target": f"{sk['feature']}\\FirstLimit\\Length", "formula": "Kalinlik"}]))


def r_edit(T):
    ps = ok(T.call("get_design_state"))
    feats = [f for b in ps["bodies"] for f in b["features"]]
    pad = next(f["name"] for f in feats if f["type"] == "Pad")
    hole = next(f["name"] for f in feats if f["type"] == "Hole")
    ok(T.call("edit_feature", feature=pad, changes={"length": 15}))
    ok(T.call("edit_feature", feature=hole, changes={"diameter": 12}))


def s_edit(T):
    _new(T, "Mevcut")
    ok(T.call("pad", profile=rect(100, 60), length=10))
    ok(T.call("hole", face=TOP, position=[0, 0, 10], diameter=8, through_all=True))


def r_assembly(T):
    _new(T, "Levha")
    ok(T.call("pad", profile=rect(60, 60), length=10))
    ok(T.call("hole", face=TOP, position=[0, 0, 10], diameter=10, through_all=True))
    ok(T.call("save_document"))
    _new(T, "Pim")
    ok(T.call("pad", profile=circle(10), length=30))
    ok(T.call("save_document"))
    ok(T.call("new_product", name="PimMontaj"))
    a = ok(T.call("add_component", source="Levha.CATPart"))["instance"]
    b = ok(T.call("add_component", source="Pim.CATPart", origin=[80, 0, 0]))["instance"]
    ok(T.call("add_assembly_constraint", type="fix", a={"instance": a, "element": "component"}))
    cyl = {"type": "cylindrical"}
    ok(T.call("add_assembly_constraint", type="coincidence", a={"instance": a, "element": cyl}, b={"instance": b, "element": cyl}))
    bottom = {"axis": "-Z", "side": "min"}
    ok(T.call("add_assembly_constraint", type="coincidence", a={"instance": a, "element": bottom}, b={"instance": b, "element": bottom},
              orientation="same"))


def r_drawing(T):
    ok(T.call("create_drawing"))


# ------------------------------------------------------------------ ek denetimler
def x_thread(T, ws):
    def threads(s):
        _, part = s.part_document(None)
        out = []
        for i in range(1, part.MainBody.Shapes.Count + 1):
            sh = part.MainBody.Shapes.Item(i)
            try:
                if sh.ThreadingMode == 0:
                    out.append(round(sh.ThreadDiameter.Value, 2))
            except Exception:  # noqa: BLE001 - Hole olmayan feature
                pass
        return out
    got = T.run(threads)
    return [] if 6.0 in got else [f"M6 dişi yok (bulunan: {got or 'hiç'})"]


def x_params(T, ws):
    """Parametreler gerçekten geometriyi sürüyor mu: Boy = 120 yapılınca hacim büyümeli."""
    r = T.call("define_parameters", parameters={"Boy": 120})
    if not r.ok:
        return [f"Boy değiştirilemedi: {r.data.get('error')}"]
    m = ok(T.call("measure"))
    want = 120 * 40 * 10
    return [] if abs(m["volume_mm3"] - want) < 0.005 * want else [f"Boy = 120 iken hacim {m['volume_mm3']}, beklenen {want}"]


def x_corner(T, ws):
    """Delik üst yüzde bir köşeye 15 ve 12 mm uzakta (uzun kenar boyunca 15)."""
    d = ok(T.call("inspect_part"))
    h = (d.get("holes") or [{}])[0]
    if h.get("from_left") is None:
        return ["delik bulunamadı"]
    out = []
    if h.get("through") or abs((h.get("depth") or 0) - 12) > 0.05:
        out.append(f"derinlik {h.get('depth')} (boydan boya: {h.get('through')}), beklenen 12")
    pos = [h["from_left"], h["from_bottom"]]
    if abs(pos[0] - 15) > 0.05 or abs(pos[1] - 12) > 0.05:
        out.append(f"konum soldan/alttan {pos}, beklenen [15, 12]")
    return out


def x_assembly(T, ws):
    c = ok(T.call("check_assembly"))
    out = [f"{c['interference_count']} girişim"] if c.get("interference_count") else []
    return out + ([f"kısıt sorunu: {c['constraint_problems']}"] if c.get("constraint_problems") else [])


def x_drawing(T, ws):
    pdf, dr = list(Path(ws).rglob("*.pdf")), list(Path(ws).rglob("*.CATDrawing"))
    return ([] if pdf and max(p.stat().st_size for p in pdf) > 5000 else ["PDF yok"]) + ([] if dr else ["CATDrawing yok"])


_plate = lambda t, d: 100 * 60 * t - 4 * PI * d * d / 4 * t  # noqa: E731
TASKS = [
    Task("kup", "Delikli küp", "58×58×58 mm bir küp yap, üst yüzün tam ortasından Ø10 boydan boya delik aç.",
         r_cube, 58**3 - PI * 25 * 58, (58, 58, 58), {10: 1}),
    Task("plaka", "Dört delikli plaka", "100×60 mm, 10 mm kalınlıkta bir plaka yap. Dört köşeye, kenarlardan 10'ar mm içeride Ø8 boydan boya delik aç.",
         r_plate, _plate(10, 8), (100, 60, 10), {8: 4}),
    Task("braket", "L braket", "L profilli bir braket yap: taban 80 mm uzun ve 12 mm kalın, dik kol toplam 50 mm yüksek ve 20 mm kalın, genişlik 40 mm. "
         "Tabana, serbest uçtan 20 mm içeride ve yan kenarlardan 10'ar mm uzakta iki tane Ø9 boydan boya delik aç.",
         r_bracket, (80 * 12 + 20 * 38) * 40 - 2 * PI * 20.25 * 12, (80, 40, 50), {9: 2}),
    Task("flans", "Flanş", "Ø100 çapında 12 mm kalınlıkta flanş yap. Ortada Ø30 delik, Ø75 delik dairesi üzerinde eşit aralıklı 6 tane Ø9 delik olsun.",
         r_flange, PI * 12 * (2500 - 225 - 6 * 20.25), (100, 100, 12), {30: 1, 9: 6}),
    Task("mil", "Kademeli mil", "Kademeli bir mil yap: ilk 40 mm'si Ø30, sonraki 30 mm'si Ø20.",
         r_shaft, PI * (225 * 40 + 100 * 30), (30, 30, 70)),
    Task("kutu", "Üstü açık kutu", "Dış ölçüleri 80×50×30 mm olan, üstü açık, duvar ve taban kalınlığı 3 mm bir kutu yap. Köşeler keskin kalsın.",
         r_box, 80 * 50 * 30 - 74 * 44 * 27, (80, 50, 30)),
    Task("yuvarlak", "Köşeleri yuvarlak plaka", "80×50×8 mm bir plaka yap, dört dikey köşesini R10 yuvarla.",
         r_rounded, (80 * 50 - (4 - PI) * 100) * 8, (80, 50, 8)),
    Task("yay", "Basma yayı", "Tel çapı 2 mm, ortalama çapı 16 mm, serbest boyu 40 mm, 8 aktif sarımlı, uçları kapalı ve taşlanmış bir basma yayı yap.",
         r_spring, PI * 10 * math.hypot(16 * PI, 4) * 0.95, (18, 18, 40), tol_pct=8),
    Task("dis", "M6 dişli delik", "30×30×15 mm bir blok yap, üst yüzün ortasına boydan boya M6 dişli delik aç.",
         r_thread, 30 * 30 * 15 - PI * 6.25 * 15, (30, 30, 15), extra=x_thread),
    Task("kor_delik", "Yüzeyden ölçülü kör delik", "60×40×20 mm bir blok yap (60 mm X yönünde, 40 mm Y yönünde). Üst yüze, yukarıdan bakınca soldan 15 mm, alttan 12 mm "
         "uzağa Ø10, 12 mm derinliğinde düz tabanlı delik aç.",
         r_blind, 60 * 40 * 20 - PI * 25 * 12, (60, 40, 20), {10: 1}, tol_pct=0.7, extra=x_corner),
    Task("parametrik", "Parametrik plaka", "80×40×10 mm bir plaka yap; boyu 'Boy', eni 'En', kalınlığı 'Kalinlik' adlı parametrelere bağlı olsun.",
         r_params, 80 * 40 * 10, (80, 40, 10), extra=x_params),
    Task("duzenle", "Var olan parçayı düzenleme", "Açık olan Mevcut parçasının kalınlığını 15 mm, deliğinin çapını 12 mm yap. Yeni parça açma.",
         r_edit, 100 * 60 * 15 - PI * 36 * 15, (100, 60, 15), {12: 1}, setup=s_edit),
    Task("montaj", "Pim montajı", "60×60×10 mm, ortasında Ø10 boydan boya delik olan bir levha ve Ø10×30 mm bir pim yap. İkisini montajda birleştir: pim delikte, "
         "alt yüzleri aynı hizada olsun.", r_assembly, None, (60, 60, 30), extra=x_assembly, kind="product"),
    Task("resim", "Teknik resim", "Açık olan Mevcut parçasının ölçülü teknik resmini çıkar, PDF olarak da kaydet.",
         r_drawing, setup=s_edit, extra=x_drawing, kind="drawing"),
]


def check(T, task: Task, ws) -> list[str]:
    """Görevin sonucunu ölçer; boş liste = geçti."""
    out: list[str] = []
    try:
        if task.kind == "product":
            size = ok(T.call("check_assembly"))["bounding_box"]["size"]
        elif task.kind == "part":
            m = ok(T.call("measure"))
            size = m["bounding_box"]["size"]
            if task.volume and abs(m["volume_mm3"] - task.volume) > task.tol_pct / 100 * task.volume:
                out.append(f"hacim {m['volume_mm3']:.1f}, beklenen {task.volume:.1f} (±%{task.tol_pct:g})")
        else:
            size = None
        if size and task.size and any(abs(a - b) > 0.2 for a, b in zip(sorted(size), sorted(task.size))):
            out.append(f"boyut {size}, beklenen {task.size}")
        if task.holes:
            got: dict[float, int] = {}
            for h in ok(T.call("inspect_part")).get("holes", []):
                got[round(h["diameter"], 1)] = got.get(round(h["diameter"], 1), 0) + 1
            want = {float(k): v for k, v in task.holes.items()}
            if got != want:
                out.append(f"delikler {got}, beklenen {want}")
        if task.extra:
            out += task.extra(T, ws)
    except (Failed, KeyError, TypeError) as exc:
        out.append(f"ölçülemedi: {exc}")
    return out
