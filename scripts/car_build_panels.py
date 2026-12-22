"""Panel tabanlı araç gövdesini CATIA'da kurar (AracPanel.CATPart). Her panel ayrı fonksiyon; panel eklendikçe büyür.

Önce: blueprint_car.py -> contours.json, car_panels.py -> panels.json.
Kullanım (CATIA açık): python scripts/car_build_panels.py work/car [--views]
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from catia_aibot.tools import CatiaTools  # noqa: E402

NAME = "AracPanel"


class Builder:
    def __init__(self, folder: Path):
        self.W = folder
        self.D = f"{NAME}.CATPart"
        self.T = CatiaTools(workspace=folder)
        self.log = []

    def c(self, tool, **kw):
        args = kw if tool == "new_part" else {"document": self.D, **kw}
        r = self.T.call(tool, args).data
        if not r.get("ok"):
            raise SystemExit(f"{tool} {kw.get('name')}: {r.get('error')} {r.get('hint') or ''}")
        self.log.append((tool, kw.get("name"), r.get("area_mm2"), r.get("removed_mm2")))
        return r

    def curve(self, file, key, name, st, **kw):
        return self.c("spline_curve", source={"file": file, "key": f"curves3d.{key}"}, name=name, set=st, **kw)

    def wall(self, file, key, name):
        """Plan çizgisinden (z = 0) Z boyunca dikey kesici duvar."""
        self.curve(file, key, f"{name}_cizgi", "Kesiciler")
        return self.c("extrude_surface", profile=f"{name}_cizgi", direction="Z", length=2000, length2=500, name=name,
                      set="Kesiciler")

    def hide(self, names=(), sets=()):
        def run(s):
            doc = s.app.Documents.Item(self.D)
            sel = doc.Selection
            sel.Clear()
            for n in sets:
                try:
                    sel.Add(doc.Part.HybridBodies.Item(n))
                except Exception:  # noqa: BLE001
                    pass
            for n in names:
                sel.Add(doc.Part.FindObjectByName(n))
            if sel.Count:
                sel.VisProperties.SetShow(1)
            sel.Clear()
        self.T.run(run)


def reference(b: Builder, cont: dict, pan: dict) -> None:
    for key in ("side_top", "bottom_front", "bottom_sill", "bottom_rear"):
        b.curve("contours.json", key, f"Yan_{key}", "Referans")
    b.curve("contours.json", "plan_outline", "Ust_sol", "Referans")
    b.curve("contours.json", "plan_outline", "Ust_sag", "Referans", mirror_y=True)
    for tag, w in cont["wheels"].items():
        b.c("circle_curve", center=[w["x"], 0, w["radius"]], radius=w["radius"], axis="Y", name=f"Teker_{tag}",
            set="Referans")
    for key in pan["curves3d"]:
        if key.startswith("kar_"):
            b.curve("panels.json", key, key, "Karakter_Cizgileri")
    b.wall("contours.json", "plan_outline", "Duvar_dis_hat")


def hood(b: Builder, pan: dict) -> str:
    """Kaput: hafif bombeli tek yüzey; dış hat, kaput kenarı ve ön cam tabanı duvarlarıyla kesilir, aynalanır."""
    secs = sorted(k for k in pan["curves3d"] if re.fullmatch(r"kaput_k\d\d", k))
    for k in secs:
        b.curve("panels.json", k, k, "Kaput_Kesitler")
    b.c("loft_surface", sections=["kaput_k[0-9][0-9]"], name="Kaput_ham", set="Paneller")
    b.wall("panels.json", "kaput_kenar_plan", "Duvar_kaput_kenar")
    b.wall("panels.json", "cowl_plan", "Duvar_cowl")
    s = b.c("split_surface", element="Kaput_ham", cutter="Duvar_dis_hat", keep="larger", name="Kaput_k1", set="Paneller")
    s = b.c("split_surface", element=s["element"], cutter="Duvar_kaput_kenar", keep="larger", name="Kaput_k2",
            set="Paneller")
    s = b.c("split_surface", element=s["element"], cutter="Duvar_cowl", keep="larger", name="Kaput_sol", set="Paneller")
    b.c("symmetry", element="Kaput_sol", plane="ZX", name="Kaput_sag", set="Paneller")
    b.c("join_surfaces", elements=["Kaput_sol", "Kaput_sag"], name="Kaput", set="Paneller")
    b.hide(names=["Kaput_sol", "Kaput_sag"], sets=["Kaput_Kesitler"])
    return "Kaput"


def loft_from(b: Builder, pan: dict, prefix: str, name: str, set_name: str, guides=()) -> str:
    """panels.json'daki '<prefix>_kNN' kesitlerini kurar ve loft eder; guides: kılavuz eğri adları (önceden kurulmuş)."""
    for k in sorted(k for k in pan["curves3d"] if re.fullmatch(rf"{prefix}_k\d\d", k)):
        b.curve("panels.json", k, k, set_name)
    b.c("loft_surface", sections=[f"{prefix}_k[0-9][0-9]"], guides=list(guides), name=name, set="Paneller")
    return name


def cut(b: Builder, element: str, cutters: list[str], name: str) -> str:
    for i, ct in enumerate(cutters):
        element = b.c("split_surface", element=element, cutter=ct, keep="larger",
                      name=name if i == len(cutters) - 1 else f"{name}_c{i + 1}", set="Paneller")["element"]
    return element


def arch_cutter(b: Builder, pan: dict, tag: str) -> str:
    w = pan["wheels"]["front" if tag == "on" else "rear"]
    b.c("circle_curve", center=[w["x"], 0, w["radius"]], radius=w["radius"] + 45.0, axis="Y", name=f"Davlumbaz_{tag}",
        set="Kesiciler")
    b.c("extrude_surface", profile=f"Davlumbaz_{tag}", direction="Y", length=1300, length2=1300,
        name=f"Kesici_davlumbaz_{tag}", set="Kesiciler")
    return f"Kesici_davlumbaz_{tag}"


def side_panels(b: Builder, pan: dict) -> None:
    """Ön çamurluk (tepe + yan), kapı (raf + yüz) ve yan etek. Her biri iki yüzeyin birleşimi: aralarındaki kenar keskin
    karakter çizgisi (omuz kırılımı, kapı alt kenarı). Çamurluk ile kapı arasında kapı aralığı (DOOR_GAP)."""
    for key in ("kapi_on_camurluk_plan", "kapi_on_kapi_plan", "kapi_arka_kapi_plan"):
        b.wall("panels.json", key, "Duvar_" + key.replace("_plan", ""))
    on, arka = arch_cutter(b, pan, "on"), arch_cutter(b, pan, "arka")
    for g in ("camurluk_kirilim", "kapi_kirilim"):
        b.curve("panels.json", g, g, "Karakter_Cizgileri")
    # ön çamurluk
    t = cut(b, loft_from(b, pan, "camurluk_tepe", "Camurluk_tepe_ham", "Camurluk_Kesitler", ["camurluk_kirilim"]),
            ["Duvar_kaput_kenar", "Duvar_kapi_on_camurluk"], "Camurluk_tepe")
    y = cut(b, loft_from(b, pan, "camurluk_yan", "Camurluk_yan_ham", "Camurluk_Kesitler", ["camurluk_kirilim"]),
            ["Duvar_kapi_on_camurluk", on], "Camurluk_yan")
    b.c("join_surfaces", elements=[t, y], name="Camurluk_on_sol", set="Paneller")
    # kapı
    r = cut(b, loft_from(b, pan, "kapi_raf", "Kapi_raf_ham", "Kapi_Kesitler", ["kapi_kirilim"]),
            ["Duvar_kapi_on_kapi", "Duvar_kapi_arka_kapi"], "Kapi_raf")
    f = cut(b, loft_from(b, pan, "kapi_yan", "Kapi_yan_ham", "Kapi_Kesitler", ["kapi_kirilim"]),
            ["Duvar_kapi_on_kapi", "Duvar_kapi_arka_kapi"], "Kapi_yuz")
    b.c("join_surfaces", elements=[r, f], name="Kapi_sol", set="Paneller")
    # yan etek
    cut(b, loft_from(b, pan, "etek", "Etek_ham", "Etek_Kesitler"), [on, arka], "Etek_sol")
    for n in ("Camurluk_on", "Kapi", "Etek"):
        b.c("symmetry", element=f"{n}_sol", plane="ZX", name=f"{n}_sag", set="Paneller")
    b.hide(names=["Camurluk_tepe", "Camurluk_yan", "Kapi_raf", "Kapi_yuz"],
           sets=["Camurluk_Kesitler", "Kapi_Kesitler", "Etek_Kesitler"])


GLASS = {"color": [95, 125, 150], "opacity": 0.35}   # cam: koyu mavi-gri, saydam
BODY = {"color": [200, 205, 210]}                      # gövde: açık gümüş


def windshield(b: Builder, pan: dict) -> None:
    """Ön cam (saydam) + A sütunları (opak). Cam: cowl, A sütunu ve üst çerçeve duvarlarıyla kesilir."""
    b.wall("panels.json", "a_sutun_plan", "Duvar_a_sutun")
    b.wall("panels.json", "cam_ust_plan", "Duvar_cam_ust")
    cam = cut(b, loft_from(b, pan, "cam_on", "Cam_on_ham", "Cam_Kesitler"),
              ["Duvar_cowl", "Duvar_a_sutun", "Duvar_cam_ust"], "Cam_on_sol")
    b.c("symmetry", element=cam, plane="ZX", name="Cam_on_sag", set="Paneller")
    b.c("join_surfaces", elements=["Cam_on_sol", "Cam_on_sag"], name="On_cam", set="Paneller")
    loft_from(b, pan, "a_sutun", "A_sutun_sol", "Cam_Kesitler")
    b.c("symmetry", element="A_sutun_sol", plane="ZX", name="A_sutun_sag", set="Paneller")
    b.hide(names=["Cam_on_sol", "Cam_on_sag"], sets=["Cam_Kesitler"])
    b.c("set_appearance", elements=["On_cam"], color=GLASS["color"], opacity=GLASS["opacity"])


SOFT_TOP = {"color": [45, 45, 50]}                     # yumuşak tavan: antrasit kumaş


def roof_and_side_glass(b: Builder, pan: dict) -> None:
    """Yumuşak tavan (cam üst çerçevesi, tavan kenarı ve arka uç duvarlarıyla kesilir) + yan camlar (saydam)."""
    b.wall("panels.json", "tavan_kenar_plan", "Duvar_tavan_kenar")
    b.wall("panels.json", "tavan_arka_plan", "Duvar_tavan_arka")
    t = cut(b, loft_from(b, pan, "tavan", "Tavan_ham", "Tavan_Kesitler"),
            ["Duvar_cam_ust", "Duvar_tavan_kenar", "Duvar_tavan_arka"], "Tavan_sol")
    b.c("symmetry", element=t, plane="ZX", name="Tavan_sag", set="Paneller")
    b.c("join_surfaces", elements=["Tavan_sol", "Tavan_sag"], name="Tavan", set="Paneller")
    loft_from(b, pan, "yan_cam", "Yan_cam_sol", "Tavan_Kesitler")
    b.c("symmetry", element="Yan_cam_sol", plane="ZX", name="Yan_cam_sag", set="Paneller")
    b.hide(names=["Tavan_sol", "Tavan_sag"], sets=["Tavan_Kesitler"])
    b.c("set_appearance", elements=["Tavan"], color=SOFT_TOP["color"])
    b.c("set_appearance", elements=["Yan_cam_sol", "Yan_cam_sag"], color=GLASS["color"], opacity=GLASS["opacity"])


def rear_quarter(b: Builder, pan: dict) -> None:
    """Arka omuz (tepe + yan, ortak kırılım kılavuzu), bagaj kapağı ve tavanın yan kumaşı."""
    b.wall("panels.json", "bagaj_kenar_plan", "Duvar_bagaj_kenar")
    b.wall("panels.json", "kapi_arka_omuz_plan", "Duvar_kapi_arka_omuz")
    b.curve("panels.json", "omuz_kirilim", "omuz_kirilim", "Karakter_Cizgileri")
    t = cut(b, loft_from(b, pan, "omuz_tepe", "Omuz_tepe_ham", "Omuz_Kesitler", ["omuz_kirilim"]),
            ["Duvar_kapi_arka_omuz", "Duvar_bagaj_kenar"], "Omuz_tepe")
    y = cut(b, loft_from(b, pan, "omuz_yan", "Omuz_yan_ham", "Omuz_Kesitler", ["omuz_kirilim"]),
            ["Duvar_kapi_arka_omuz", "Kesici_davlumbaz_arka"], "Omuz_yan")
    b.c("join_surfaces", elements=[t, y], name="Arka_omuz_sol", set="Paneller")
    b.c("symmetry", element="Arka_omuz_sol", plane="ZX", name="Arka_omuz_sag", set="Paneller")
    b.c("symmetry", element="Duvar_bagaj_kenar", plane="ZX", name="Duvar_bagaj_kenar_sag", set="Kesiciler")
    cut(b, loft_from(b, pan, "bagaj", "Bagaj_ham", "Omuz_Kesitler"),
        ["Duvar_tavan_arka", "Duvar_bagaj_kenar", "Duvar_bagaj_kenar_sag"], "Bagaj")
    loft_from(b, pan, "tavan_yan", "Tavan_yan_sol", "Omuz_Kesitler")
    b.c("symmetry", element="Tavan_yan_sol", plane="ZX", name="Tavan_yan_sag", set="Paneller")
    b.hide(names=["Omuz_tepe", "Omuz_yan"], sets=["Omuz_Kesitler"])
    b.c("set_appearance", elements=["Arka_omuz_sol", "Arka_omuz_sag", "Bagaj"], color=BODY["color"])
    b.c("set_appearance", elements=["Tavan_yan_sol", "Tavan_yan_sag"], color=SOFT_TOP["color"])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("--views", action="store_true")
    a = ap.parse_args()
    b = Builder(Path(a.folder).resolve())
    b.T.run(lambda s: [s.app.Documents.Item(i).Close() for i in range(s.app.Documents.Count, 0, -1)
                       if s.app.Documents.Item(i).Name == b.D])
    if (b.W / b.D).exists():
        shutil.copy2(b.W / b.D, b.W / f"{NAME}_onceki.CATPart")
    cont = json.loads((b.W / "contours.json").read_text(encoding="utf-8"))
    pan = json.loads((b.W / "panels.json").read_text(encoding="utf-8"))
    b.c("new_part", name=NAME)
    reference(b, cont, pan)
    hood(b, pan)
    side_panels(b, pan)
    windshield(b, pan)
    roof_and_side_glass(b, pan)
    rear_quarter(b, pan)
    b.c("set_appearance", elements=["Kaput", "Camurluk_on_sol", "Camurluk_on_sag", "Kapi_sol", "Kapi_sag", "Etek_sol",
                                    "Etek_sag", "A_sutun_sol", "A_sutun_sag"], color=BODY["color"])
    b.hide(sets=["Kesiciler"])
    b.T.call("save_document", {"document": b.D})
    for tool, nm, area, rem in b.log:
        if tool in ("join_surfaces",) or (tool == "split_surface" and not (nm or "").count("_c")):
            print(f"  {tool} {nm}: {area:,.0f} mm²" + (f" (kesilen {rem:,.0f})" if rem else ""))
    if a.views:
        b.hide(sets=["Referans", "Karakter_Cizgileri"])
        for im in b.T.call("screenshot", {"views": ["iso", "front", "right", "iso_back"]}).data.get("images", []):
            print(im["path"])


if __name__ == "__main__":
    main()
