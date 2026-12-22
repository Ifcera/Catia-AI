"""Uyumluluk testi: bu bilgisayardaki CATIA sürümünde asistanın hangi işlevleri çalışıyor?

Yapay zekâ kullanmaz, token harcamaz, anahtar istemez. CATIA V5'i açın ve çalıştırın (yaklaşık bir dakika):

    .venv\\Scripts\\python.exe scripts\\compat_check.py

Kendi açtığı parçaları kaydetmeden kapatır; sizin belgelerinize dokunmaz. Rapor work/uyumluluk/ altına yazılır;
GitHub'da paylaşılabilir (kullanıcı adı, klasör yolu ya da lisans bilgisi içermez).
"""
from __future__ import annotations

import platform
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

import benchmark  # noqa: E402
from benchmark_tasks import TASKS, Task, ok, r_cube, r_plate, rect  # noqa: E402

from catia_aibot.tools import CatiaTools  # noqa: E402


def p_surfaces(T):
    ok(T.call("new_part", name="Yuzey"))
    for i, x in enumerate((0, 50, 100)):
        ok(T.call("spline_curve", points=[[x, -40, 0], [x, 0, 20 + 5 * i], [x, 40, 0]], name=f"k_{i}", set="TK"))
    ok(T.call("loft_surface", sections=["k_*"], name="Loft", set="TK"))
    ok(T.call("symmetry", element="Loft", plane="XY", name="Ayna", set="TK"))
    ok(T.call("join_surfaces", elements=["Loft", "Ayna"], name="Bir", set="TK"))
    ok(T.call("set_appearance", elements=["Bir"], color=[90, 120, 200], opacity=0.5))


def p_inspect(T):
    r_cube(T)
    ok(T.call("inspect_part", show=True))
    ok(T.call("inspect_part", show=False))


def p_files(T):
    r_plate(T)
    ok(T.call("apply_material", material="Steel"))
    ok(T.call("save_document", export=["stl", "step"]))
    ok(T.call("screenshot", views=["iso"]))


def p_undo(T):
    """Mesajı geri al: eklenen pad yok olmalı."""
    ok(T.call("new_part", name="GeriAl"))
    ok(T.call("pad", profile=rect(20, 20), length=10))
    sp = T.run(lambda s: s.journal.savepoint())
    ok(T.call("pad", profile=rect(10, 10), length=30))
    T.run(lambda s: s.journal.rollback_to(sp))
    v = ok(T.call("measure"))["volume_mm3"]
    if abs(v - 4000) > 1:
        raise RuntimeError(f"geri alma sonrası hacim {v}, beklenen 4000")


PROBES = [Task("yuzey", "GSD yüzeyleri (spline, loft, simetri, birleştirme, saydamlık)", "", p_surfaces, kind="probe"),
          Task("incele", "İncele: ölçüleri parça üzerinde gösterme", "", p_inspect, kind="probe"),
          Task("dosya", "Malzeme, kaydetme, STL/STEP, ekran görüntüsü", "", p_files, kind="probe"),
          Task("geri_al", "Geri alma", "", p_undo, kind="probe")]


def catia_info(T) -> dict:
    def work(s):
        c = s.app.SystemConfiguration
        out = {}
        for k in ("Version", "Release", "ServicePack", "OperatingSystem"):
            try:
                out[k] = getattr(c, k)
            except Exception as exc:  # noqa: BLE001
                out[k] = f"okunamadı ({exc.__class__.__name__})"
        return out
    return T.run(work)


def scrub(text: str) -> str:
    """Hata metinlerindeki klasör yollarını (kullanıcı adı içerebilir) siler."""
    return re.sub(r"[A-Za-z]:\\[^\s'\"|;)]*", "<yol>", text)


def main() -> int:
    sys.stdout.reconfigure(line_buffering=True, encoding="utf-8")
    out_dir = ROOT / "work" / "uyumluluk" / time.strftime("%Y%m%d_%H%M%S")
    out_dir.mkdir(parents=True)
    T = CatiaTools(workspace=out_dir)
    try:
        if not T.run(lambda s: s.is_connected()):
            print("CATIA açık değil. CATIA V5'i açıp yeniden çalıştırın.")
            return 2
        info = catia_info(T)
        name = f"CATIA V{info['Version']} R{info['Release']} SP{info['ServicePack']}"
        print(name)
        results = benchmark.run_all(T, PROBES + TASKS, lambda T_, task, ws: task.reference(T_) or {}, out_dir)
    finally:
        T.close()
    for r in results:
        r["problems"] = [scrub(p) for p in r["problems"]]
    text = benchmark.markdown(results, f"Uyumluluk — {name}")
    text += (f"\n- CATIA platformu: {info['OperatingSystem']}\n- Windows: {platform.version()}\n"
             f"- Python: {platform.python_version()} ({platform.architecture()[0]})\n- Tarih: {time.strftime('%Y-%m-%d')}\n")
    (out_dir / "rapor.md").write_text(text, encoding="utf-8")
    print(f"\n{sum(r['passed'] for r in results)} / {len(results)} çalışıyor → {out_dir / 'rapor.md'}")
    return 0 if all(r["passed"] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
