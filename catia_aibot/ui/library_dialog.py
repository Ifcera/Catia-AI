"""Parça kütüphanesi penceresi: şablon seç, ölçüleri yaz, CATIA'da oluştur. Yapay zekâ çağrısı yapmaz."""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QPushButton, QVBoxLayout, QWidget)

from ..i18n import t


def parse_number(text: str) -> float:
    """'12,5', '12.5' ya da '12,5 mm' -> 12.5"""
    return float(text.strip().lower().removesuffix("mm").removesuffix("deg").strip().replace(",", "."))


class LibraryDialog(QDialog):
    def __init__(self, ctl, workspace: str, parent=None):
        super().__init__(parent)
        self.ctl = ctl
        self.setWindowTitle(t("Parça kütüphanesi"))
        self.resize(560, 420)
        self.fields: dict[str, QLineEdit] = {}
        self.entry: dict | None = None
        lay = QVBoxLayout(self)
        body = QHBoxLayout()
        self.list = QListWidget()
        self.list.setIconSize(QSize(72, 54))
        self.list.setMinimumWidth(210)
        body.addWidget(self.list, 1)
        right = QVBoxLayout()
        self.desc = QLabel("")
        self.desc.setObjectName("muted")
        self.desc.setWordWrap(True)
        right.addWidget(self.desc)
        self.form_box = QWidget()
        self.form = QFormLayout(self.form_box)
        right.addWidget(self.form_box)
        right.addStretch(1)
        body.addLayout(right, 1)
        lay.addLayout(body, 1)
        self.status = QLabel(t("Yükleniyor…"))
        self.status.setWordWrap(True)
        lay.addWidget(self.status)
        row = QHBoxLayout()
        self.part_name = QLineEdit()
        self.part_name.setPlaceholderText(t("Yeni parça adı"))
        self.create_btn = QPushButton(t("Oluştur"))
        self.create_btn.setObjectName("primary")
        self.create_btn.setEnabled(False)
        close = QPushButton(t("Kapat"))
        row.addWidget(self.part_name, 1)
        row.addWidget(self.create_btn)
        row.addWidget(close)
        lay.addLayout(row)
        self.list.currentItemChanged.connect(lambda cur, _: self._select(cur))
        self.create_btn.clicked.connect(self._create)
        close.clicked.connect(self.accept)
        ctl.library_listed.connect(self._listed)
        ctl.library_created.connect(self._created)
        ctl.library(workspace)

    def _listed(self, entries: list):
        self.list.clear()
        for e in entries:
            it = QListWidgetItem(e["name"])
            it.setData(Qt.ItemDataRole.UserRole, e)
            if e.get("image"):
                it.setIcon(QIcon(e["image"]))
            self.list.addItem(it)
        self.status.setText("" if entries else t("Kütüphane boş. Asistana “bu parçayı parametrik yap ve kütüphaneye ekle” deyin."))
        if entries:
            self.list.setCurrentRow(0)

    def _select(self, item):
        while self.form.rowCount():
            self.form.removeRow(0)
        self.fields = {}
        self.entry = item.data(Qt.ItemDataRole.UserRole) if item else None
        self.create_btn.setEnabled(self.entry is not None)
        if self.entry is None:
            return
        self.desc.setText(self.entry.get("description") or "")
        for name, p in (self.entry.get("parameters") or {}).items():
            edit = QLineEdit(f"{p['value']:g}")
            unit = "°" if "deg" in p.get("text", "") else "mm" if "mm" in p.get("text", "") else ""
            self.form.addRow(f"{name} ({unit})" if unit else name, edit)
            self.fields[name] = edit
        self.part_name.setText(self.entry["name"].replace(" ", "_") + "_1")

    def _create(self):
        values = {}
        for k, e in self.fields.items():
            try:
                values[k] = parse_number(e.text())
            except ValueError:
                self.status.setText(t("'{k}' için sayı yazın.").format(k=k))
                e.setFocus()
                return
        name = self.part_name.text().strip()
        if not name:
            self.status.setText(t("Yeni parçaya bir ad verin."))
            return
        self.create_btn.setEnabled(False)
        self.status.setText(t("Oluşturuluyor…"))
        self.ctl.create_from_library(self.entry["name"], name, values)

    def _created(self, ok: bool, msg: str):
        self.status.setText(("✓ " if ok else "") + msg)
        self.create_btn.setEnabled(True)
