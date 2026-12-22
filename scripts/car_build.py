"""Araç gövdesini CATIA'da baştan kurar (asistanın genel GSD araçlarıyla): referans tel kafes, kesitler, loft, simetri,
uç kapakları, teker davlumbazları ve teker yuvaları. Önce blueprint_car.py ve car_sections.py çalıştırılmış olmalı.

Kullanım (CATIA açık): python scripts/car_build.py work/car [--name AracGovde] [--views]
Var olan aynı adlı belge kapatılır; önceki dosya <ad>_onceki.CATPart olarak yedeklenir.
"""
from __future__ import annotations

import argparse
import json
import math
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
from car_sections import interp  # noqa: E402

from catia_aibot.tools import CatiaTools  # noqa: E402

CLEAR, DEPTH, INSET = 45.0, 380.0, 75.0  # davlumbaz boşluğu, teker yuvası derinliği, yuvanın duvardan içeride bitişi


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("--name", default="AracGovde")
    ap.add_argument("--views", action="store_true", help="Sonda ekran görüntüsü al")
    a = ap.parse_args()
    W = Path(a.folder).resolve()
    D = f"{a.name}.CATPart"
    T = CatiaTools(workspace=W)
    log = []

    def c(n, **kw):
        r = T.call(n, {"document": D, **kw} if n != "new_part" else kw).data
        if not r.get("ok"):
            raise SystemExit(f"{n} {kw.get('name')}: {r.get('error')} {r.get('hint') or ''}")
        log.append((n, kw.get("name"), r.get("area_mm2") or r.get("length_mm")))
        return r

    T.run(lambda s: [s.app.Documents.Item(i).Close() for i in range(s.app.Documents.Count, 0, -1)
                     if s.app.Documents.Item(i).Name == D])
    if (W / D).exists():
        shutil.copy2(W / D, W / f"{a.name}_onceki.CATPart")
    cont = json.loads((W / "contours.json").read_text(encoding="utf-8"))
    secs = json.loads((W / "sections.json").read_text(encoding="utf-8"))["curves3d"]
    c("new_part", name=a.name)

    # 1) referans tel kafes (blueprint görünüşleri kendi düzlemlerinde)
    for key in ("side_top", "bottom_front", "bottom_sill", "bottom_rear"):
        c("spline_curve", source={"file": "contours.json", "key": f"curves3d.{key}"}, name=f"Yan_{key}", set="Yan_Gorunus")
    c("spline_curve", source={"file": "contours.json", "key": "curves3d.plan_outline"}, name="Ust_sol", set="Ust_Gorunus")
    c("spline_curve", source={"file": "contours.json", "key": "curves3d.plan_outline"}, mirror_y=True, name="Ust_sag",
      set="Ust_Gorunus")
    for tag, w in cont["wheels"].items():
        c("circle_curve", center=[w["x"], 0, w["radius"]], radius=w["radius"], axis="Y", name=f"Teker_{tag}", set="Tekerler")

    # 2) kesitler -> yarım gövde loft -> simetri -> birleşim
    names = sorted(k for k in secs if k.startswith("sec_"))
    for k in names:
        c("spline_curve", source={"file": "sections.json", "key": f"curves3d.{k}"}, name=k, set="Kesitler")
    c("loft_surface", sections=["sec_*"], name="Govde_sol", set="Yuzeyler")
    c("symmetry", element="Govde_sol", plane="ZX", name="Govde_sag", set="Yuzeyler")
    c("join_surfaces", elements=["Govde_sol", "Govde_sag"], name="Govde", set="Yuzeyler")

    # 3) burun ve kuyruk kapakları
    for tag, key in (("burun", names[0]), ("kuyruk", names[-1])):
        p6 = secs[key][-1]
        c("symmetry", element=key, plane="ZX", name=f"{key}_sag", set="Kesitler")
        c("spline_curve", points=[p6, [p6[0], -p6[1], p6[2]]], name=f"{tag}_alt", set="Kesitler")
        c("fill_surface", boundaries=[key, f"{tag}_alt", f"{key}_sag"], name=f"Kapak_{tag}", set="Yuzeyler")
    c("join_surfaces", elements=["Govde", "Kapak_burun", "Kapak_kuyruk"], name="Govde_kabuk", set="Yuzeyler")

    # 4) teker davlumbazları + teker yuvaları
    Wc = [[p[0], p[1]] for p in cont["curves3d"]["plan_outline"]]
    Bc = sorted([[p[0], p[2]] for k in ("bottom_front", "bottom_sill", "bottom_rear") for p in cont["curves3d"][k]])
    body = "Govde_kabuk"
    for tag, w in cont["wheels"].items():
        x, r = w["x"], w["radius"]
        R = r + CLEAR
        c("circle_curve", center=[x, 0, r], radius=R, axis="Y", name=f"Davlumbaz_{tag}", set="Davlumbaz")
        c("extrude_surface", profile=f"Davlumbaz_{tag}", direction="Y", length=1300, length2=1300, name=f"Kesici_{tag}",
          set="Davlumbaz")
        body = c("split_surface", element=body, cutter=f"Kesici_{tag}", keep="larger", name=f"Govde_{tag}",
                 set="Yuzeyler")["element"]
        Wa, B = interp(Wc, x), interp(Bc, x) + 5
        phi0 = math.asin(max(-1.0, min(1.0, (B - r) / R)))
        pts = [[round(x + R * math.cos(t), 2), round(Wa - DEPTH, 2), round(r + R * math.sin(t), 2)]
               for t in (phi0 + (math.pi - 2 * phi0) * i / 16 for i in range(17))]
        c("spline_curve", points=pts, name=f"Yuva_yay_{tag}", set="Davlumbaz")
        c("extrude_surface", profile=f"Yuva_yay_{tag}", direction="Y", length=DEPTH - INSET, name=f"Yuva_sol_{tag}",
          set="Yuzeyler")
        c("symmetry", element=f"Yuva_sol_{tag}", plane="ZX", name=f"Yuva_sag_{tag}", set="Yuzeyler")

    # yardımcıları gizle, kaydet
    def hide(s):
        doc = s.app.Documents.Item(D)
        sel = doc.Selection
        sel.Clear()
        for n in ("Kesitler", "Davlumbaz", "Yan_Gorunus", "Ust_Gorunus", "Tekerler"):
            sel.Add(doc.Part.HybridBodies.Item(n))
        for n in ("Govde_sol", "Govde_sag", "Govde", "Kapak_burun", "Kapak_kuyruk", "Govde_kabuk"):
            sel.Add(doc.Part.FindObjectByName(n))
        sel.VisProperties.SetShow(1)
        sel.Clear()

    T.run(hide)
    T.call("save_document", {"document": D})
    print(f"{len(log)} işlem; son gövde: {body}")
    for n, nm, v in log:
        if n in ("loft_surface", "join_surfaces", "split_surface", "fill_surface"):
            print(f"  {n} {nm}: {v:,.0f} mm²")
    if a.views:
        for im in T.call("screenshot", {"views": ["iso", "front", "top", "right"]}).data.get("images", []):
            print(im["path"])


if __name__ == "__main__":
    main()
