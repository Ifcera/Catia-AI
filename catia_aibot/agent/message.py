"""Kullanıcı mesajının başına eklenen ön bilgi: ortam, çalışma modu, ek görseller, CATIA seçimi.

Tüm sağlayıcılar ve Claude Code köprüsü aynı metni kullanır. Değişken bilgi burada durur, sistem prompt'unda değil
(prompt önbelleği bozulmasın).
"""
from __future__ import annotations

import json
import time
from pathlib import Path

# Kullanıcının arayüzde seçtiği çalışma modu (rehberdeki "Çalışma modları" bölümüyle aynı adlar)
MODES = {
    "auto": "Otomatik — işin ağırlığına göre Hızlı ya da Derin çalışmayı rehberdeki ölçüte göre sen seç.",
    "quick": "Hızlı — hazırlık adımı yok, en az tur, yalnız gerekli kontrol (expect) ve en fazla bir görüntü.",
    "deep": "Derin — önce hazırlık (referans görseli varsa blueprint_contours / blueprint_zoom, kesitler için "
            "section_family), parça parça modelle, her adımı ölç ve görüntüyle doğrula. Uzun sürmesi normal.",
}
DEFAULT_MODE = "auto"


def plan_blocked_result() -> dict:
    """Plan gösterildikten sonra, kullanıcı yanıt vermeden gelen araç çağrılarına dönen sonuç."""
    return {"ok": False, "error": "Plan kullanıcının onayını bekliyor; araç çalıştırılmadı.",
            "hint": "Turu bitir. Kullanıcı onayladıktan sonra bu çağrıyı yeniden yap."}


def _relative(path: str | Path, workspace) -> str:
    try:
        return Path(path).resolve().relative_to(Path(workspace).resolve()).as_posix()
    except (ValueError, OSError, TypeError):
        return Path(path).name


def image_notes(images, workspace) -> list[str]:
    """Her görselin ne olduğunu söyler: CATIA görünümü mü, kullanıcının eklediği dosya mı?"""
    notes = []
    for i, p in enumerate(images or [], start=1):
        if Path(p).parent.name == "captures":
            notes.append(f"[Görsel {i}: kullanıcının o anki CATIA görünümü.]")
        else:
            notes.append(f"[Görsel {i}: kullanıcının eklediği referans (fotoğraf/eskiz/çizim). "
                         f"Dosya: {_relative(p, workspace)}]")
    return notes


def preamble(workspace, images, context: str | None, notes: list[str], first: bool, mode: str | None = None) -> list[str]:
    pre = []
    if first:
        pre.append(f"[Ortam: CATIA V5. Çalışma klasörü: {workspace or '(seçilmedi)'}. Tarih: {time.strftime('%Y-%m-%d')}.]")
    if mode in MODES and (first or mode != DEFAULT_MODE):
        pre.append(f"[Çalışma modu: {MODES[mode]}]")
    pre += notes
    pre += image_notes(images, workspace)
    if context:
        pre.append(f"[CATIA'da seçili öğeler (kullanıcı bağlam olarak ekledi): {context}]")
    return pre


def tool_result_text(data: dict, limit: int) -> str:
    text = json.dumps(data, ensure_ascii=False, default=str)
    if len(text) <= limit:
        return text
    return json.dumps({"ok": data.get("ok", True), "truncated": True, "partial": text[:limit],
                       "note": f"Sonuç {len(text)} karakterdi; daha dar filtreyle tekrar isteyin."}, ensure_ascii=False)
