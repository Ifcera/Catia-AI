"""Asistanın sınavı: görevleri verir, sonucu CATIA'da ölçer, başarı / süre / token tablosu çıkarır.

    .venv\\Scripts\\python.exe scripts\\benchmark.py --self-test            # yapay zekâ yok: denetleyicileri doğrular
    .venv\\Scripts\\python.exe scripts\\benchmark.py --only kup flans       # Claude Code (abonelik) ile iki görev
    .venv\\Scripts\\python.exe scripts\\benchmark.py --provider openai --mode quick
    .venv\\Scripts\\python.exe scripts\\benchmark.py --list

--self-test dışındaki koşular token harcar. CATIA açık olmalı; koşu sırasında CATIA'da çalışmayın.
Sonuçlar work/sinav/<tarih>/sonuc.json ve sonuc.md dosyalarına yazılır.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

from benchmark_tasks import TASKS, Failed, Task, check  # noqa: E402

from catia_aibot.tools import CatiaTools  # noqa: E402

APPROVE = "Onaylıyorum, plandaki gibi yap. Eksik ölçü varsa makul değeri kendin seç, soru sorma."


def documents(T) -> set[str]:
    return set(T.run(lambda s: [s.app.Documents.Item(i).Name for i in range(1, s.app.Documents.Count + 1)]))


def close_new(T, before: set[str]) -> None:
    """Yalnız bu görevde asistanın açtığı belgeleri kaydetmeden kapatır (kaydedilenler çalışma klasöründe durur)."""
    from catia_aibot.tools.document import _close_quietly

    def work(s):
        names = [s.app.Documents.Item(i).Name for i in range(1, s.app.Documents.Count + 1)]
        mine = [n for n in names if n not in before and n in s.own_docs]
        for n in sorted(mine, key=lambda n: not n.endswith(("CATProduct", "CATDrawing"))):  # önce montaj ve resim
            try:
                _close_quietly(s.app.Documents.Item(n))
            except Exception:  # noqa: BLE001
                pass
    T.run(work)


def run_reference(T, task: Task, ws) -> dict:
    """Önce yanlış bir parçada denetleyici 'kaldı' demeli, sonra örnek çözümde 'geçti'."""
    if not task.setup:
        T.call("new_part", name="Yanlis")
        T.call("pad", profile={"support": "XY", "elements": [{"type": "rectangle", "center": [0, 0], "width": 10, "height": 11}]}, length=12)
    if not check(T, task, ws):
        raise Failed("denetleyici yanlış parçayı da kabul ediyor")
    task.reference(T)
    return {}


def agent_runner(provider: str, model, effort: str, mode: str):
    from catia_aibot.agent import Agent, AgentConfig
    from catia_aibot.agent.claude_code import ClaudeCodeAgent, claude_status

    if provider == "claude_code" and not claude_status()["logged_in"]:
        raise SystemExit("Claude Code oturumu açık değil: terminalde 'claude auth login' çalıştırın.")

    def run(T, task: Task, ws) -> dict:
        calls = {"tools": 0, "tool_errors": 0}

        def on_event(e):
            if e.kind == "tool_result":
                calls["tools"] += 1
                calls["tool_errors"] += not e.data["ok"]

        # her görev yeni sohbette: önceki görevin bağlamı sonucu etkilemesin
        agent = (ClaudeCodeAgent(T, ws, on_event=on_event, model=model, effort=effort) if provider == "claude_code"
                 else Agent(T, AgentConfig(provider=provider, model=model, effort=effort), on_event=on_event))
        try:
            r = agent.send(task.prompt, mode=mode)
            for _ in range(2):
                if r.status != "plan":
                    break
                r = agent.send(APPROVE, mode=mode)
            u = agent.usage.as_dict(agent.model if provider != "claude_code" else "")
            return {"status": r.status, "agent_error": r.error, "reply": (r.text or "")[-600:], "model": agent.model, **calls,
                    **{k: u[k] for k in ("requests", "input", "output", "cache_read", "cache_write", "cost_usd")}}
        finally:
            if hasattr(agent, "close"):
                agent.close()
    return run


def run_all(T, tasks, runner, out_dir: Path, keep=False, log=print) -> list[dict]:
    results = []
    for task in tasks:
        ws = out_dir / task.id
        ws.mkdir(parents=True, exist_ok=True)
        T.set_workspace(ws)
        before = documents(T)
        rec = {"id": task.id, "title": task.title}
        t0 = time.monotonic()
        try:
            if task.setup:
                task.setup(T)
            t0 = time.monotonic()
            rec.update(runner(T, task, ws))
            rec["seconds"] = round(time.monotonic() - t0, 1)
            if rec.get("status") in ("error", "stopped", "step_limit"):
                rec["problems"] = [f"asistan bitiremedi: {rec['status']} {rec.get('agent_error') or ''}".strip()]
            else:
                rec["problems"] = check(T, task, ws)
        except Failed as exc:
            rec.update(seconds=round(time.monotonic() - t0, 1), problems=[f"araç hatası: {exc}"])
        except Exception as exc:  # noqa: BLE001 - bir görev diğerlerini durdurmasın
            rec.update(seconds=round(time.monotonic() - t0, 1), problems=[f"{exc.__class__.__name__}: {exc}"])
        rec["passed"] = not rec["problems"]
        results.append(rec)
        log(f"[{'GEÇTİ' if rec['passed'] else 'KALDI'}] {task.title:32s} {rec['seconds']:6.1f} sn  {'; '.join(rec['problems'])[:300]}")
        if not keep:
            close_new(T, before)
        (out_dir / "sonuc.json").write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    return results


def markdown(results: list[dict], heading: str) -> str:
    with_ai = any("requests" in r for r in results)
    head = "| Görev | Sonuç | Süre (sn) |" + (" Araç (hatalı) | Tur | Giriş + önbellek | Çıkış |" if with_ai else "") + " Not |"
    rows = [f"# {heading}", "", f"**{sum(r['passed'] for r in results)} / {len(results)} geçti**", "", head,
            "|" + "---|" * (head.count("|") - 1)]
    for r in results:
        ai = ""
        if with_ai:
            total_in = sum(r.get(k) or 0 for k in ("input", "cache_read", "cache_write"))
            ai = f" {r.get('tools', '-')} ({r.get('tool_errors', '-')}) | {r.get('requests', '-')} | {total_in:,} | {r.get('output') or 0:,} |"
        rows.append(f"| {r['title']} | {'geçti' if r['passed'] else '**kaldı**'} | {r['seconds']} |{ai} {'; '.join(r['problems']).replace('|', '/')} |")
    return "\n".join(rows) + "\n"


def main() -> int:
    sys.stdout.reconfigure(line_buffering=True, encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--provider", default="claude_code", choices=["claude_code", "claude", "openai", "gemini"])
    ap.add_argument("--model")
    ap.add_argument("--effort", default="medium", choices=["low", "medium", "high", "xhigh", "max"])
    ap.add_argument("--mode", default="auto", choices=["auto", "quick", "deep"])
    ap.add_argument("--only", nargs="+", metavar="GÖREV")
    ap.add_argument("--self-test", action="store_true", help="Yapay zekâ olmadan örnek çözümlerle denetleyicileri doğrula")
    ap.add_argument("--keep", action="store_true", help="Oluşan belgeleri CATIA'da açık bırak")
    ap.add_argument("--list", action="store_true")
    a = ap.parse_args()
    if a.list:
        for t in TASKS:
            print(f"{t.id:12s} {t.prompt}")
        return 0
    unknown = set(a.only or []) - {t.id for t in TASKS}
    if unknown:
        ap.error(f"bilinmeyen görev: {sorted(unknown)} (--list ile bakın)")
    tasks = [t for t in TASKS if not a.only or t.id in a.only]
    runner = run_reference if a.self_test else agent_runner(a.provider, a.model, a.effort, a.mode)
    who = "örnek çözümler" if a.self_test else f"{a.provider} {a.model or ''} · {a.mode} · {a.effort}".replace("  ", " ")
    out_dir = ROOT / "work" / "sinav" / time.strftime("%Y%m%d_%H%M%S")
    out_dir.mkdir(parents=True)
    T = CatiaTools(workspace=out_dir)
    try:
        if not T.run(lambda s: s.is_connected()):
            print("CATIA açık değil.")
            return 2
        results = run_all(T, tasks, runner, out_dir, a.keep)
    finally:
        T.close()
    (out_dir / "sonuc.md").write_text(markdown(results, f"Sınav — {who}"), encoding="utf-8")
    print(f"\n{sum(r['passed'] for r in results)} / {len(results)} geçti → {out_dir / 'sonuc.md'}")
    return 0 if all(r["passed"] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
