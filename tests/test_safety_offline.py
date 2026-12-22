"""Güvenlik ağı: asistanın kendi nesneleri, belge kapatma, dosya yedeği, yarım sketch, güvenli ifade (CATIA gerekmez)."""
from __future__ import annotations

from types import SimpleNamespace as NS

import pytest

from catia_aibot.catia.errors import ToolError
from catia_aibot.catia.session import CatiaSession
from catia_aibot.expr import ExprError, evaluate
from catia_aibot.tools import document as D
from catia_aibot.tools import sketch as S
from catia_aibot.ui.labels import input_summary


class Doc:
    def __init__(self, name, saved=True, full=None):
        self.Name, self.Saved, self.FullName, self.closed = name, saved, full or name, False
        self.Product = NS(PartNumber=name.split(".")[0])

    def Close(self):
        self.closed = True

    def SaveAs(self, path):
        with open(path, "w") as f:
            f.write("yeni")
        self.Name, self.FullName, self.Saved = path.replace("\\", "/").rsplit("/", 1)[-1], path, True


def session(tmp_path, doc):
    s = CatiaSession(tmp_path)
    s.document = lambda name=None: doc
    return s


def test_created_object_is_recognised_after_rename(tmp_path):
    doc, pad = Doc("P.CATPart"), NS(Name="Pad.1")
    s = session(tmp_path, doc)
    s.mark_created(doc, pad)
    pad.Name = "Taban"
    assert s.is_created(doc, "Taban") and not s.is_created(doc, "Pad.1")
    assert not s.is_created(Doc("Baska.CATPart"), "Taban")


def test_users_unsaved_document_is_never_closed(tmp_path):
    doc = Doc("Kullanici.CATPart", saved=False)
    s = session(tmp_path, doc)
    for kw in ({}, {"discard_changes": True}):
        with pytest.raises(ToolError, match="kullanıcının açtığı"):
            D.close_document(s, doc.Name, **kw)
    assert not doc.closed


def test_own_unsaved_document_needs_explicit_discard(tmp_path):
    doc = Doc("A.CATPart", saved=False)
    s = session(tmp_path, doc)
    s.own_docs.add(doc.Name)
    with pytest.raises(ToolError, match="kaydedilmemiş"):
        D.close_document(s, doc.Name)
    s.journal.begin("m")
    D.close_document(s, doc.Name, discard_changes=True)
    s.journal.end()
    assert doc.closed
    s.journal.undo_last()
    assert s.journal.last_irreversible == ["A.CATPart belgesi kapatıldı"]


def test_save_backs_up_a_different_existing_file(tmp_path):
    (tmp_path / "Kol.CATPart").write_text("eski")
    doc = Doc("Kol.CATPart", saved=False)
    s = session(tmp_path, doc)
    out = D.save_document(s)
    assert (tmp_path / "Kol.CATPart").read_text() == "yeni"
    assert open(out["backup_of_previous_file"]).read() == "eski"
    assert "backup_of_previous_file" not in D.save_document(s)  # aynı belgenin yeniden kaydı yedeklenmez


def test_ids_follow_document_saved_under_another_name(tmp_path):
    doc = Doc("Part1.CATPart")
    s = session(tmp_path, doc)
    s.topo_ids["Part1.CATPart"] = {"anahtar": "F3"}
    s.sketch_meta[("Part1.CATPart", "Sketch.1")] = {"elements": {}}
    D.save_document(s, filename="Kol")
    assert s.topo_ids == {"Kol.CATPart": {"anahtar": "F3"}} and ("Kol.CATPart", "Sketch.1") in s.sketch_meta


def test_half_failed_sketch_edit_is_undone(tmp_path, monkeypatch):
    geo, deleted = [], []

    class Builder:
        def __init__(self, s, doc, part, sk, meta):
            self.meta, self.created, self.dof = meta, [], 0

        def add_element(self, el, i, auto):
            if el["type"] == "bozuk":
                raise ToolError("bilinmeyen öğe")
            o = NS(Name=el["type"])
            geo.append(o)
            self.created.append(o)
            self.meta["elements"][el["type"]] = {"_": o.Name}

        def close(self):
            pass

    sk = NS(Name="Sketch.1", Constraints=NS(Count=0), GeometricElements=NS(Count=0), OpenEdition=lambda: None,
            CloseEdition=lambda: None)
    doc = Doc("P.CATPart")
    s = session(tmp_path, doc)
    s.part_document = lambda d=None: (doc, NS())
    s.find_object = lambda p, n: sk
    s.typename = lambda o: "Sketch"
    s.delete_objects = lambda d, objs, missing_ok=True: deleted.extend(objs)
    monkeypatch.setattr(S, "_Builder", Builder)
    sp = s.journal.savepoint()
    with pytest.raises(ToolError):
        S.add_to_sketch(s, "Sketch.1", elements=[{"type": "circle"}, {"type": "bozuk"}])
    s.journal.rollback_to(sp)
    assert deleted == geo and len(geo) == 1
    assert s.sketch_meta[("P.CATPart", "Sketch.1")]["elements"] == {}


def test_missing_centre_on_curve_support_means_curve_start():
    a, b = S._shift_elements([{"type": "circle", "radius": 1}, {"type": "rectangle", "corner": [0, 0], "width": 1, "height": 1}], 30, 5)
    assert a["center"] == [30, 5] and b["corner"] == [30, 5] and "center" not in b


@pytest.mark.parametrize("bad", ["1/0", "sqrt(-1)", "min", "(-8)**0.5", "x.y", "__import__('os')", "a", "9**99",
                                 "(" * 9 + "9" + "**10)" * 9])
def test_expression_errors_are_reported(bad):
    with pytest.raises(ExprError):
        evaluate(bad, {})


def test_expression_values():
    assert evaluate("H - 45*(y/745)**2 if y < 800 else 0", {"H": 100, "y": 745}) == 55
    assert evaluate("lerp(0, 10, smoothstep(0, 1, 0.5))", {}) == 5


def test_step_summaries_without_diameter_or_sketch():
    assert input_summary("hole", {"thread": {"size": "M2"}, "through_all": True}) == "M2 · sonuna kadar"
    assert input_summary("hole", {"diameter": 5, "depth": 3, "positions": [[0, 0, 0]] * 4}) == "Ø5 · × 4 · 3 mm"
    assert input_summary("pad", {"profile": {}, "length": 10}) == "10 mm"


def test_formula_typos_are_found():
    from catia_aibot.tools.parametric import unknown_names

    known = {"Boy", "Cap", "Kalinlik"}
    assert unknown_names("Boy/2 + 5mm - max(Cap, 3 mm)*sin(30deg)", known) == []
    assert unknown_names("Boyy*2 + Çap", known) == ["Boyy", "Çap"]
    assert unknown_names("`PartBody\\Pad.1\\FirstLimit\\Length` + 2.5mm", known) == []
