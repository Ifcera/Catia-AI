"""Parametrik parçalar, parça kütüphanesi ve var olan feature'ı düzenleme.

- Kullanıcı parametreleri (Boy, DelikCapi…) ve formüller normal CATIA parametre/ilişkileridir; kullanıcı elle de değiştirir.
- Kütüphane: parametrik CATPart'ların şablon olarak saklandığı <çalışma klasörü>/kutuphane klasörü. Şablondan parça
  üretmek model çağrısı gerektirmez: kopya açılır, parametreler yazılır, CATIA günceller.

R20'de doğrulananlar: Parameters.CreateDimension(ad, "LENGTH"|"ANGLE", değer), Relations.CreateFormula(ad, not, hedef, metin),
Documents.NewFrom(yol) (şablon dosyası değişmez).
"""
from __future__ import annotations

import json
import re
import shutil
import time
from pathlib import Path

import pywintypes

from ..catia.errors import ToolError, com_error_text
from ..catia.measure import body_volume_mm3
from ..catia.session import CatiaSession, r3
from .features import _params, _short
from .registry import DOC_PROP, tool

LIB_DIR = "kutuphane"
NAME_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]*")
KINDS = {"mm": "LENGTH", "deg": "ANGLE"}


# =================================================================== yardımcılar
def user_parameters(part) -> dict:
    """Parçanın kök düzeyindeki sayısal kullanıcı parametreleri: ad -> COM nesnesi."""
    out = {}
    try:
        direct = part.Parameters.RootParameterSet.DirectParameters
        items = [direct.Item(i) for i in range(1, direct.Count + 1)]
    except (pywintypes.com_error, AttributeError):
        items = [p for p in _params(part, None) if p.Name.count("\\") == 1]
    for p in items:
        name = _short(p.Name)
        if "\\" in name or not NAME_RE.fullmatch(name):
            continue
        try:
            if isinstance(p.Value, (int, float)) and not isinstance(p.Value, bool):
                out[name] = p
        except pywintypes.com_error:
            continue
    return out


def find_parameter(part, name: str):
    """Tam ad, son kısım ya da ölçünün sahibi ('Sketch.1\\Length.5', 'Fillet.1') ile tek bir parametre bulur."""
    ps = [p for p in _params(part, None) if not p.Name.endswith(("\\Activity", "\\Mode", "\\mode"))]
    exact = [p for p in ps if p.Name == name or _short(p.Name) == name or p.Name.endswith("\\" + name)]
    found = exact or [p for p in ps if ("\\" + name + "\\") in ("\\" + p.Name) and _is_number(p)]
    if not found:
        raise ToolError(f"'{name}' parametresi bulunamadı.", hint="list_parameters ile adları alın.")
    if len(found) > 1:
        raise ToolError(f"'{name}' birden fazla parametreye uyuyor.", hint=str([_short(p.Name) for p in found][:10]))
    return found[0]


def _is_number(p) -> bool:
    try:
        return isinstance(p.Value, (int, float)) and not isinstance(p.Value, bool)
    except pywintypes.com_error:
        return False


def driving_formula(p):
    """Parametreyi süren formül (yoksa None)."""
    try:
        return p.OptionalRelation
    except (pywintypes.com_error, AttributeError):
        return None


FORMULA_WORDS = {"mm", "cm", "m", "km", "in", "ft", "deg", "rad", "sqrt", "sin", "cos", "tan", "asin", "acos", "atan", "abs",
                 "min", "max", "round", "int", "ceil", "floor", "exp", "ln", "log", "mod", "PI", "pi", "if", "else", "and", "or",
                 "not", "true", "false"}


def unknown_names(formula: str, known) -> list[str]:
    """Formülde geçen ama parçada olmayan adlar. R20 bunları hata vermeden 0 kabul ediyor (doğrulandı)."""
    text = re.sub(r"`[^`]*`", " ", formula)                 # ters tırnaklı tam adlar CATIA'ya bırakılır
    text = re.sub(r"\d+(\.\d+)?\s*(mm|cm|m|deg|rad|in)?\b", " ", text)
    return sorted({w for w in re.findall(r"[^\W\d]\w*", text) if w not in FORMULA_WORDS and w not in known})


def _checked_update(s: CatiaSession, part, bad0: set, message: str) -> None:
    bad = set(s.update(part)) - bad0
    if bad:
        raise ToolError(f"{message}: update hatası {sorted(bad)}. Değişiklik geri alındı.",
                        hint="Değer ya da formül geometriyle çelişiyor olabilir.")


# =================================================================== parametre + formül
@tool(
    "define_parameters",
    """Adlandırılmış parça parametreleri oluşturur/değiştirir: parameters {Boy: 58, Aci: {value: 30, unit: 'deg'}, Adet: {value: 4, unit: ''}} (birimsiz sayı = mm). Ad yalnız harf/rakam/_ (Türkçe karaktersiz).""",
    {"properties": {"document": DOC_PROP, "parameters": {"type": "object"}}, "required": ["parameters"]},
    category="parametric",
)
def define_parameters(s: CatiaSession, parameters: dict, document=None):
    doc, part = s.part_document(document)
    have = user_parameters(part)
    bad0 = set(s.failing_features(part))
    for name, spec in parameters.items():
        if not NAME_RE.fullmatch(name):
            raise ToolError(f"'{name}' parametre adı olamaz.", hint="Yalnız a–z, 0–9 ve _ kullanın, harfle başlayın (ör. DelikCapi).")
        value, unit = (spec.get("value"), spec.get("unit", "mm")) if isinstance(spec, dict) else (spec, "mm")
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            raise ToolError(f"'{name}' için sayı gerekli.")
        if name in have:
            p, old = have[name], have[name].Value
            s.journal.record(f"{name} = {old}", lambda p=p, old=old, part=part: (setattr(p, "Value", old), part.Update()))
            p.Value = float(value)
            continue
        ps = part.Parameters
        if unit in KINDS:
            p = ps.CreateDimension(name, KINDS[unit], float(value))
        elif unit in ("", None):
            p = ps.CreateInteger(name, value) if isinstance(value, int) else ps.CreateReal(name, value)
        else:
            raise ToolError(f"Bilinmeyen birim '{unit}'.", hint="mm, deg ya da '' (birimsiz)")
        s.journal.record(f"{name} parametresini sil", lambda ps=ps, n=p.Name: ps.Remove(n))
    _checked_update(s, part, bad0, "Parametreler uygulanamadı")
    return {"parameters": {n: p.ValueAsString() for n, p in user_parameters(part).items()}}


@tool(
    "link_parameters",
    """Ölçüleri parametrelere formülle bağlar: links [{target: 'Pad.1\\\\FirstLimit\\\\Length' | 'Sketch.1\\\\Length.5', formula: 'Boy/2 + 5mm'}]. Formülde sabit sayılara birim yaz (5mm). Bağlanan ölçü artık yalnız parametreyle değişir.""",
    {"properties": {"document": DOC_PROP, "links": {"type": "array", "items": {
        "type": "object", "properties": {"target": {"type": "string"}, "formula": {"type": "string"}},
        "required": ["target", "formula"]}}}, "required": ["links"]},
    category="parametric",
)
def link_parameters(s: CatiaSession, links: list, document=None):
    doc, part = s.part_document(document)
    bad0 = set(s.failing_features(part))
    rel, done = part.Relations, []
    known = set(user_parameters(part))
    for ln in links:
        missing = unknown_names(ln["formula"], known)
        if missing:
            raise ToolError(f"Formülde tanımsız ad var: {missing} ({ln['formula']}).",
                            hint=f"Parametreler: {sorted(known)}. Eksikse önce define_parameters ile tanımlayın.")
        p = find_parameter(part, ln["target"])
        old = driving_formula(p)
        if old is not None:
            raise ToolError(f"'{ln['target']}' zaten bir formüle bağlı: {old.Value}")
        before = p.Value
        try:
            f = rel.CreateFormula(f"F_{re.sub(r'[^A-Za-z0-9]+', '_', ln['target'])[-40:]}", "", p, ln["formula"])
        except pywintypes.com_error as exc:
            raise ToolError(f"Formül kurulamadı ({ln['target']} = {ln['formula']}): {com_error_text(exc)}",
                            hint=f"Parametreler: {list(user_parameters(part))}. Sabitlere birim yazın (5mm).") from None
        s.journal.record(f"{ln['target']} formülünü kaldır",
                         lambda f=f, p=p, v=before: (rel.Remove(f.Name), setattr(p, "Value", v)))
        done.append((ln["target"], p, before))
    _checked_update(s, part, bad0, "Formüller uygulanamadı")
    return {"linked": [{"target": t, "value": p.ValueAsString(), "changed": abs(p.Value - b) > 1e-6} for t, p, b in done]}


# =================================================================== var olan feature'ı düzenleme
def _limit(kind):
    def get(f):
        return getattr(f, kind).Dimension
    return get


# feature türü -> {alan: ölçü nesnesi}
EDITABLE = {
    "Pad": {"length": _limit("FirstLimit"), "second_length": _limit("SecondLimit")},
    "Pocket": {"depth": _limit("FirstLimit"), "second_depth": _limit("SecondLimit")},
    "Shaft": {"angle": lambda f: f.FirstAngle, "second_angle": lambda f: f.SecondAngle},
    "Groove": {"angle": lambda f: f.FirstAngle, "second_angle": lambda f: f.SecondAngle},
    "Hole": {"diameter": lambda f: f.Diameter, "depth": _limit("BottomLimit"), "head_diameter": lambda f: f.HeadDiameter,
             "head_depth": lambda f: f.HeadDepth, "head_angle": lambda f: f.HeadAngle},
    "ConstRadEdgeFillet": {"radius": lambda f: f.Radius},
    "Chamfer": {"length": lambda f: f.Length1, "length2": lambda f: f.Length2, "angle": lambda f: f.Angle},
    "RectPattern": {"count1": lambda f: f.FirstDirectionRepartition.InstancesCount,
                    "spacing1": lambda f: f.FirstDirectionRepartition.Spacing,
                    "count2": lambda f: f.SecondDirectionRepartition.InstancesCount,
                    "spacing2": lambda f: f.SecondDirectionRepartition.Spacing},
    "CircPattern": {"count": lambda f: f.AngularRepartition.InstancesCount,
                    "angle_step": lambda f: f.AngularRepartition.AngularSpacing},
    "Thickness": {"thickness": lambda f: f.Offset},
    "Shell": {"inside_thickness": lambda f: f.InternalThickness, "outside_thickness": lambda f: f.ExternalThickness},
}


def _editable(s: CatiaSession, obj) -> dict:
    out = {}
    for key, get in EDITABLE.get(s.typename(obj), {}).items():
        try:
            out[key] = (get(obj), r3(get(obj).Value))
        except (pywintypes.com_error, AttributeError):
            continue  # bu tür/limit için geçerli değil (ör. sonuna kadar delikte derinlik)
    return out


@tool(
    "edit_feature",
    """Var olan bir feature'ın ölçülerini okur ya da değiştirir (kullanıcının kendi parçası da olur). changes boşsa düzenlenebilir alanları döndürür; ör. pad {length}, hole {diameter, depth}, fillet {radius}, chamfer {length}, rect_pattern {count1, spacing1}. Sketch ölçüleri için list_parameters + set_parameter.""",
    {"properties": {"document": DOC_PROP, "feature": {"type": "string"}, "changes": {"type": "object"}}, "required": ["feature"]},
    category="parametric", expect=True,
)
def edit_feature(s: CatiaSession, feature: str, changes: dict | None = None, document=None):
    doc, part = s.part_document(document)
    obj = s.find_object(part, feature)
    fields = _editable(s, obj)
    if not fields:
        raise ToolError(f"'{feature}' ({s.typename(obj)}) için doğrudan düzenlenebilir ölçü yok.",
                        hint="list_parameters(filter=…) + set_parameter kullanın.")
    if not changes:
        return {"feature": feature, "type": s.typename(obj), "values": {k: v for k, (_, v) in fields.items()}}
    body = _owner_body(s, part, obj)
    v0 = body_volume_mm3(s, doc, part, body)
    bad0 = set(s.failing_features(part))
    old = {}
    for key, value in changes.items():
        if key not in fields:
            raise ToolError(f"'{feature}' içinde '{key}' alanı yok.", hint=f"Alanlar: {list(fields)}")
        p, old[key] = fields[key]
        f = driving_formula(p)
        if f is not None:
            raise ToolError(f"'{key}' bir formüle bağlı ({f.Value}); doğrudan değiştirilemez.",
                            hint="Formüldeki parametreyi define_parameters ile değiştirin.")
        raw = p.Value
        s.journal.record(f"{feature} {key} = {r3(raw)}", lambda p=p, raw=raw, part=part: (setattr(p, "Value", raw), part.Update()))
        p.Value = int(value) if key.startswith("count") else float(value)
    _checked_update(s, part, bad0, f"{feature} değiştirilemedi")
    v1 = body_volume_mm3(s, doc, part, body)
    return {"feature": feature, "body": body.Name, "old": old, "new": {k: r3(fields[k][0].Value) for k in changes},
            "volume_mm3": r3(v1), "volume_change_mm3": r3(v1 - v0)}


def _owner_body(s: CatiaSession, part, obj):
    for i in range(1, part.Bodies.Count + 1):
        b = part.Bodies.Item(i)
        for j in range(1, b.Shapes.Count + 1):
            if b.Shapes.Item(j).Name == obj.Name:
                return b
    return part.MainBody


# =================================================================== kütüphane
def _entry_name(name: str) -> str:
    safe = re.sub(r"[^\w\- ]+", "", name, flags=re.UNICODE).strip()
    if not safe:
        raise ToolError("Geçerli bir kütüphane adı verin.")
    return safe


@tool(
    "save_to_library",
    """Parçayı parametreleriyle birlikte kütüphaneye şablon olarak kaydeder (kullanıcı isterse). Önce define_parameters + link_parameters ile parametrik olmalı.""",
    {"properties": {"document": DOC_PROP, "name": {"type": "string"}, "description": {"type": "string"}}, "required": ["name"]},
    mutating=False,
    category="parametric",
)
def save_to_library(s: CatiaSession, name: str, description: str = "", document=None):
    from .inspect_tools import capture

    doc, part = s.part_document(document)
    failing = s.failing_features(part)
    if failing:
        raise ToolError(f"Parçada update hatası var ({failing}); kütüphaneye eklenmedi.")
    entry = _entry_name(name)
    params = user_parameters(part)
    target = s.resolve_path(f"{LIB_DIR}/{entry}.CATPart")
    if target.exists():
        shutil.copy2(target, s.resolve_path(f"yedekler/{entry}_{time.strftime('%Y%m%d_%H%M%S')}.CATPart"))
    # SaveAs açık belgenin adını/yolunu değiştirirdi; bu yüzden kayıtlı dosyadan bağımsız bir kopya açılıp kaydedilir
    tmp = _copy_of_saved(s, doc)
    try:
        tmp.SaveAs(str(target))
    except pywintypes.com_error as exc:
        raise ToolError(f"Kütüphaneye kaydedilemedi: {com_error_text(exc)}") from None
    finally:
        tmp.Close()
    doc.Activate()
    info = {"name": entry, "description": description, "saved": time.strftime("%Y-%m-%d"),
            "parameters": {n: {"value": r3(p.Value), "text": p.ValueAsString()} for n, p in params.items()}}
    try:
        shot = capture(s, ["iso"], None, 400, tag="kutuphane")[0]
        shutil.move(str(shot), target.with_suffix(".jpg"))
    except (ToolError, OSError, pywintypes.com_error):
        pass
    target.with_suffix(".json").write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
    out = {"library_entry": entry, "parameters": {k: v["text"] for k, v in info["parameters"].items()}}
    if not params:
        out["warning"] = "Parçada kullanıcı parametresi yok; şablon yalnız aynı ölçüde kopya üretir."
    return out


def _copy_of_saved(s: CatiaSession, doc):
    path = Path(doc.FullName)
    if not doc.Saved or not path.exists():
        raise ToolError("Parçanın kaydedilmemiş değişiklikleri var.", hint="Önce save_document çağırın, sonra kütüphaneye ekleyin.")
    return s.app.Documents.NewFrom(str(path))


def library_entries(s: CatiaSession) -> list[dict]:
    root = s.resolve_path(f"{LIB_DIR}/x").parent
    out = []
    for f in sorted(root.glob("*.json")):
        try:
            info = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if f.with_suffix(".CATPart").exists():
            img = f.with_suffix(".jpg")
            out.append({**info, "name": f.stem, "image": str(img) if img.exists() else None})
    return out


@tool(
    "list_library",
    "Kütüphanedeki şablon parçalar ve parametreleri.",
    {"properties": {}},
    mutating=False,
    category="parametric",
    needs_catia=False,
)
def list_library(s: CatiaSession):
    return {"entries": [{k: v for k, v in e.items() if k != "image"} for e in library_entries(s)]}


@tool(
    "create_from_library",
    """Kütüphanedeki şablondan yeni parça üretir: name şablon, part_name yeni parça adı, parameters {Boy: 70} (verilmeyenler şablondaki değer).""",
    {"properties": {"name": {"type": "string"}, "part_name": {"type": "string"}, "parameters": {"type": "object"}},
     "required": ["name", "part_name"]},
    category="parametric", expect=True,
)
def create_from_library(s: CatiaSession, name: str, part_name: str, parameters: dict | None = None):
    from .document import _close_quietly, _part_numbers_in_use

    path = s.resolve_path(f"{LIB_DIR}/{_entry_name(name)}.CATPart")
    if not path.exists():
        raise ToolError(f"Kütüphanede '{name}' yok.", hint=f"Şablonlar: {[e['name'] for e in library_entries(s)]}")
    if part_name in _part_numbers_in_use(s):
        raise ToolError(f"'{part_name}' adlı bir parça zaten açık.", hint="Başka bir part_name verin.")
    doc = s.app.Documents.NewFrom(str(path))
    s.journal.record(f"{doc.Name} belgesini kapat", lambda d=doc: _close_quietly(d))
    try:
        doc.Product.PartNumber = part_name
    except pywintypes.com_error as exc:
        raise ToolError(f"Parça adı '{part_name}' verilemedi: {com_error_text(exc)}") from None
    s.forget_document(doc.Name)
    s.own_docs.add(doc.Name)
    part = doc.Part
    have = user_parameters(part)
    for k, v in (parameters or {}).items():
        if k not in have:
            raise ToolError(f"Şablonda '{k}' parametresi yok.", hint=f"Parametreler: {list(have)}")
        have[k].Value = float(v)
    bad = s.update(part)
    if bad:
        raise ToolError(f"Bu ölçülerle parça güncellenemedi: {bad}. Parça kapatıldı.",
                        hint="Ölçüler birbiriyle çelişiyor olabilir (ör. delik parçadan büyük).")
    return {"document": doc.Name, "part_number": part_name, "body": part.MainBody.Name,
            "parameters": {n: p.ValueAsString() for n, p in have.items()},
            "volume_mm3": r3(body_volume_mm3(s, doc, part, part.MainBody))}
