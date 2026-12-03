"""Native, local-only Magic Encoder interface.

The GUI is intentionally a thin client of ``core``. Inspection and encoding run
away from the Qt event thread; durable state and output ownership stay in core.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QProcess, QProcessEnvironment, QThread, QTimer, QUrl, Qt, Signal
from PySide6.QtGui import QAction, QColor, QDesktopServices, QFont, QFontDatabase, QImage, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)


STYLE = """
QWidget { background:#12151c; color:#e8ecf5; font-family:'DejaVu Sans'; font-size:12px; }
QMainWindow, QDialog { background:#12151c; }
QFrame#header { background:#191d27; border-bottom:1px solid #303747; }
QFrame#sidebar { background:#191d27; border-right:1px solid #303747; }
QFrame#card { background:#202633; border:1px solid #343e51; border-radius:8px; }
QLabel#brand { font-size:22px; font-weight:700; background:transparent; }
QLabel#muted { color:#9daac1; background:transparent; }
QLabel#section { color:#c0cbe0; font-size:11px; font-weight:700; background:transparent; }
QLabel#badge { color:#baffd6; background:#183d32; border:1px solid #2b6654; border-radius:9px; padding:4px 9px; font-size:10px; font-weight:700; }
QLabel#preview { background:#090b10; color:#8290aa; border:1px solid #303747; border-radius:7px; }
QPushButton { background:#2b3345; border:1px solid #414e66; border-radius:6px; padding:8px 12px; font-weight:600; }
QPushButton:hover { background:#37435a; border-color:#657a9f; }
QPushButton:pressed { background:#202838; }
QPushButton:disabled { color:#6e7a91; background:#1c2230; border-color:#2a3242; }
QPushButton#primary { color:#101c1a; background:#87e8c2; border:1px solid #a2f5d5; }
QPushButton#primary:hover { background:#a9f4d7; }
QPushButton#primary:disabled { color:#466659; background:#314e43; border-color:#405f52; }
QPushButton#quiet { background:transparent; border-color:#354055; padding:6px 9px; }
QToolButton { background:#2b3345; border:1px solid #414e66; border-radius:6px; padding:6px 9px; font-weight:600; text-align:left; }
QToolButton:hover { background:#37435a; border-color:#657a9f; }
QToolButton:disabled { color:#6e7a91; background:#1c2230; border-color:#2a3242; }
QToolButton#quiet { background:transparent; border-color:#354055; }
QToolButton#primary { color:#101c1a; background:#87e8c2; border:1px solid #a2f5d5; padding:8px 28px 8px 12px; }
QToolButton#primary:hover { background:#a9f4d7; }
QToolButton#primary:disabled { color:#466659; background:#314e43; border-color:#405f52; }
QToolButton::menu-button { border-left:1px solid #414e66; width:22px; }
QMenu { background:#202633; border:1px solid #414e66; padding:4px; }
QMenu::item { padding:8px 14px; }
QMenu::item:selected { background:#37435a; }
QMenu::item:disabled { color:#6e7a91; }
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox { background:#111722; border:1px solid #3a465d; border-radius:5px; padding:7px; selection-background-color:#305e71; }
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus { border-color:#87e8c2; }
QLineEdit:disabled { color:#77849b; border-color:#2a3242; }
QCheckBox { spacing:8px; background:transparent; }
QCheckBox::indicator { width:15px; height:15px; border:1px solid #60708c; border-radius:3px; background:#111722; }
QCheckBox::indicator:checked { background:#87e8c2; border-color:#a2f5d5; image:none; }
QCheckBox::indicator:disabled { border-color:#3b4558; background:#273143; }
QCheckBox::indicator:checked:disabled { border-color:#629b87; background:#497d69; }
QTableWidget { background:#151a24; alternate-background-color:#191f2b; border:1px solid #303b4f; border-radius:7px; gridline-color:#283246; selection-background-color:#2c4151; selection-color:#f0fffa; }
QTableWidget::item { padding:8px; border-bottom:1px solid #263043; }
QHeaderView::section { background:#232c3c; color:#aebdd6; border:0; border-right:1px solid #303d52; padding:10px 8px; font-weight:600; }
QTabWidget::pane { border:0; }
QTabBar::tab { color:#95a5bf; background:#161b25; border-bottom:2px solid transparent; padding:11px 16px; margin-right:5px; }
QTabBar::tab:selected { color:#a0f0d2; border-bottom:2px solid #87e8c2; }
QTabBar::tab:hover { background:#202938; }
QPlainTextEdit, QListWidget { color:#bdc9dd; background:#101620; border:1px solid #303b4f; border-radius:5px; padding:7px; }
QProgressBar { color:#c8d8ee; background:#101722; border:0; border-radius:4px; text-align:center; min-height:17px; font-size:10px; }
QProgressBar::chunk { background:#478a7b; border-radius:4px; }
QScrollArea { border:0; }
QScrollBar:vertical { background:#161d29; width:10px; margin:0; }
QScrollBar::handle:vertical { background:#45536c; min-height:25px; border-radius:4px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height:0; }
QSplitter::handle { background:#2b3547; }
QStatusBar { color:#97a9c5; background:#171e2a; border-top:1px solid #303b4f; }
QToolTip { color:#eef6ff; background:#2b364b; border:1px solid #657897; padding:5px; }
"""


def _text(value: Any) -> str:
    if value is None:
        return "Not checked"
    if isinstance(value, (str, int, float)):
        return str(value)
    return json.dumps(value, indent=2, ensure_ascii=False, default=str)


def _delivery_text(result: dict) -> str:
    rows = result.get("results", [])
    passed = sum(bool(row.get("ok")) for row in rows)
    if result.get("folder_ready"):
        headline = "READY TO DELIVER — current outputs and folder contents passed."
    elif result.get("items_ok"):
        headline = "CURRENT OUTPUTS PASSED — the delivery folder needs attention."
    else:
        headline = "DELIVERY CHECK FAILED — review the affected outputs below."
    lines = [headline, f"Checked: {result.get('checked_at', 'unverified')} · Outputs: {passed}/{len(rows)} passed."]
    issues = result.get("inventory", {}).get("issues", [])
    if issues:
        lines.append(f"Folder blockers ({len(issues)}):")
        lines.extend(f"• {item['path']}: {item.get('reason', item['classification'])}" for item in issues[:200])
        if len(issues) > 200:
            lines.append("More paths are recorded in the manifest below.")
        lines.append("")
    for row in rows:
        if not row.get("ok"):
            label = row.get("source") or row.get("job_id", "?")
            lines.append(f"{label} / {row.get('target', 'output')}: " + "; ".join(row.get("failures", [])))
    lines.extend(["", "This is a check of the files observed at the displayed time.",
                  "", "ACTUAL OBSERVATIONS", _text(result)])
    return "\n".join(lines)


def _issue_text(value: Any) -> str:
    if isinstance(value, dict):
        return str(value.get("message") or value.get("detail") or value.get("description") or _text(value))
    return str(value)


def _number(value: Any, decimals: int = 3) -> str:
    if not isinstance(value, (float, int)):
        return str(value if value is not None else "?")
    return f"{value:.{decimals}f}".rstrip("0").rstrip(".")


def _preset_dict(preset: Any) -> dict:
    if hasattr(preset, "to_dict"):
        return preset.to_dict()
    if dataclasses.is_dataclass(preset):
        return dataclasses.asdict(preset)
    return dict(preset)


class WorkThread(QThread):
    event = Signal(dict)
    result = Signal(object)
    failed = Signal(str)
    cancelled = Signal(str)

    def __init__(self, call: Callable, parent=None):
        super().__init__(parent)
        self.call = call

    def run(self):
        from .core import Cancelled

        try:
            self.result.emit(self.call(self.event.emit))
        except Cancelled as exc:
            detail = str(exc).strip()
            self.cancelled.emit("Operation cancelled. " + (detail if detail else "The saved queue and completed outputs are preserved."))
        except Exception as exc:
            self.failed.emit(f"{type(exc).__name__}: {exc}")


class PresetEditor(QDialog):
    """Editable contract values, validated by the same Preset as CLI."""

    def __init__(self, preset: Any, parent=None):
        super().__init__(parent)
        self.original = _preset_dict(preset)
        self.value = None
        self.setWindowTitle("Edit delivery preset")
        self.setMinimumSize(560, 440)
        available = self.screen().availableGeometry() if self.screen() else None
        self.resize(640, min(740, available.height() - 48) if available else 700)
        outer = QVBoxLayout(self)
        heading = QLabel("Delivery requirements")
        heading.setObjectName("brand")
        outer.addWidget(heading)
        note = QLabel("These values define your local delivery check. Platform upload approval is separate.")
        note.setObjectName("muted")
        note.setWordWrap(True)
        outer.addWidget(note)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setAccessibleName("Delivery preset settings")
        fields = QWidget()
        form = QFormLayout(fields)
        form.setVerticalSpacing(10)
        self.name = QLineEdit(str(self.original.get("name", "Custom preset")))
        form.addRow("Preset name", self.name)
        geometry = QWidget()
        row = QHBoxLayout(geometry)
        row.setContentsMargins(0, 0, 0, 0)
        self.width = QSpinBox()
        self.width.setRange(16, 8192)
        self.width.setSingleStep(2)
        self.width.setValue(int(self.original.get("width", 1080)))
        self.height = QSpinBox()
        self.height.setRange(16, 8192)
        self.height.setSingleStep(2)
        self.height.setValue(int(self.original.get("height", 1920)))
        row.addWidget(self.width)
        row.addWidget(QLabel("×"))
        row.addWidget(self.height)
        form.addRow("Output pixels", geometry)
        self.fps = QLineEdit(str(self.original.get("fps", "30/1")))
        self.fps.setToolTip("A rate such as 25, 30/1 or 30000/1001. Output uses constant frame timing.")
        form.addRow("Constant frame rate", self.fps)
        duration = QWidget()
        drow = QHBoxLayout(duration)
        drow.setContentsMargins(0, 0, 0, 0)
        self.exact_duration = QCheckBox("Exact length")
        self.exact_duration.setChecked(self.original.get("duration_seconds") is not None)
        self.duration = QDoubleSpinBox()
        self.duration.setDecimals(6)
        self.duration.setRange(0, 600)
        self.duration.setSuffix(" s")
        exact_value = self.original.get("duration_seconds")
        self.duration.setValue(float(exact_value) if exact_value is not None else 4.0)
        self.duration.setEnabled(self.exact_duration.isChecked())
        self.exact_duration.toggled.connect(self.duration.setEnabled)
        drow.addWidget(self.exact_duration)
        drow.addWidget(self.duration)
        form.addRow("Duration", duration)
        self.min_duration = QDoubleSpinBox()
        self.max_duration = QDoubleSpinBox()
        for field, key, default in ((self.min_duration, "min_duration", 3.0),
                                    (self.max_duration, "max_duration", 60.0)):
            field.setDecimals(6)
            field.setRange(0, 600)
            field.setSuffix(" s")
            field.setValue(float(self.original.get(key, default)))
        form.addRow("Minimum duration", self.min_duration)
        form.addRow("Maximum duration", self.max_duration)
        self.crf = QSpinBox()
        self.crf.setRange(0, 40)
        self.crf.setValue(int(self.original.get("crf", 20)))
        self.crf.setToolTip("H.264 quality setting. Lower numbers produce larger files.")
        form.addRow("H.264 quality (CRF)", self.crf)
        self.bitrate = QDoubleSpinBox()
        self.bitrate.setDecimals(3)
        self.bitrate.setRange(128, 512)
        self.bitrate.setSingleStep(32)
        self.bitrate.setSuffix(" kb/s")
        raw_bitrate = self.original.get("audio_bitrate", 192000)
        self.bitrate.setValue(int(raw_bitrate) / 1000)
        self.bitrate.setToolTip("Requested encoder bitrate. Simple or quiet audio can have a lower measured average; the manifest records the actual value.")
        form.addRow("Nominal AAC target", self.bitrate)
        self.sample_rate = QComboBox()
        for rate in (32000, 44100, 48000):
            self.sample_rate.addItem(f"{rate:,} Hz", rate)
        self.sample_rate.setCurrentIndex(self.sample_rate.findData(self.original.get("sample_rate", 48000)))
        form.addRow("Audio sample rate", self.sample_rate)
        self.channels = QComboBox()
        self.channels.addItem("Mono", 1)
        self.channels.addItem("Stereo", 2)
        self.channels.setCurrentIndex(self.channels.findData(self.original.get("channels", 2)))
        form.addRow("Audio channels", self.channels)
        self.peak = QDoubleSpinBox()
        self.peak.setRange(-30.0, -0.5)
        self.peak.setDecimals(6)
        self.peak.setSingleStep(0.5)
        self.peak.setSuffix(" dBFS")
        self.peak.setValue(float(self.original.get("max_peak_dbfs", -1.0)))
        form.addRow("Maximum sample peak", self.peak)
        self.fit = QComboBox()
        self.fit.addItem("Fit inside and pad black", "pad")
        self.fit.addItem("Fill frame and crop edges", "crop")
        if self.original.get("fit") == "crop":
            self.fit.setCurrentIndex(1)
        form.addRow("Geometry treatment", self.fit)
        self.captions = QCheckBox("Require a matching plain SRT sidecar")
        self.captions.setChecked(bool(self.original.get("require_captions", True)))
        form.addRow("Captions", self.captions)
        self.min_bytes = QLineEdit(str(self.original.get("min_bytes", 0)))
        self.max_bytes = QLineEdit(str(self.original.get("max_bytes", 4000000000)))
        self.min_bytes.setToolTip("Minimum size of the exported media file, in whole bytes. Use 0 for no minimum.")
        self.max_bytes.setToolTip("Maximum size of the exported media file, in whole bytes. Up to 100000000000 bytes.")
        form.addRow("Minimum file size (bytes)", self.min_bytes)
        form.addRow("Maximum file size (bytes)", self.max_bytes)
        for field, label in ((self.name, "Preset name"), (self.width, "Output width in pixels"),
                             (self.height, "Output height in pixels"), (self.fps, "Constant frame rate"),
                             (self.exact_duration, "Require exact duration"), (self.duration, "Exact duration in seconds"),
                             (self.min_duration, "Minimum duration in seconds"), (self.max_duration, "Maximum duration in seconds"),
                             (self.crf, "H.264 quality CRF"), (self.bitrate, "Nominal AAC target in kilobits per second"),
                             (self.sample_rate, "Audio sample rate"), (self.channels, "Audio channels"),
                             (self.peak, "Maximum sample peak in dBFS"), (self.fit, "Geometry treatment"),
                             (self.captions, "Require matching plain SRT sidecar"),
                             (self.min_bytes, "Minimum file size in bytes"), (self.max_bytes, "Maximum file size in bytes")):
            field.setAccessibleName(label)
        # Qt rounds displayed spin-box values. Preserve a valid source value
        # verbatim when its displayed control has not changed, so renaming a
        # high-precision preset cannot silently alter its delivery contract.
        self._initial_numbers = {key: field.value() for key, field in
                                 (("duration_seconds", self.duration), ("min_duration", self.min_duration),
                                  ("max_duration", self.max_duration), ("max_peak_dbfs", self.peak))}
        self.scroll.setWidget(fields)
        outer.addWidget(self.scroll, 1)
        fixed = QLabel("MP4 · H.264 · progressive · square pixels · AAC audio")
        fixed.setObjectName("muted")
        fixed.setWordWrap(True)
        outer.addWidget(fixed)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.accepted.connect(self.accept_values)
        self.buttons.rejected.connect(self.reject)
        outer.addWidget(self.buttons)

    def accept_values(self):
        from .core import Preset

        data = dict(self.original)
        try:
            data.update(
                name=self.name.text().strip(), width=self.width.value(), height=self.height.value(),
                fps=self.fps.text().strip(), duration_seconds=self.duration.value() if self.exact_duration.isChecked() else None,
                min_duration=self.min_duration.value(), max_duration=self.max_duration.value(),
                crf=self.crf.value(), audio_bitrate=round(self.bitrate.value() * 1000),
                sample_rate=self.sample_rate.currentData(), channels=self.channels.currentData(),
                max_peak_dbfs=self.peak.value(), fit=self.fit.currentData(), require_captions=self.captions.isChecked(),
                min_bytes=int(self.min_bytes.text().strip()), max_bytes=int(self.max_bytes.text().strip()),
            )
            for key, field in (("duration_seconds", self.duration), ("min_duration", self.min_duration),
                               ("max_duration", self.max_duration), ("max_peak_dbfs", self.peak)):
                if field.value() == self._initial_numbers[key] and self.original.get(key) is not None:
                    if key != "duration_seconds" or self.exact_duration.isChecked():
                        data[key] = self.original[key]
            value = Preset.from_dict(data)
        except Exception as exc:
            QMessageBox.warning(self, "Check preset values", str(exc))
            return
        self.value = value
        self.accept()


class SavedPresetChooser(QDialog):
    """Review a saved contract before assigning it to a future import card."""

    def __init__(self, presets, parent=None):
        super().__init__(parent)
        self.setObjectName("savedPresetChooser")
        self.setWindowTitle("Use saved preset")
        self.resize(620, 420)
        layout = QVBoxLayout(self)
        note = QLabel("Choose requirements for future imports. Queued outputs keep their reviewed settings.")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.entries = QListWidget()
        self.entries.setObjectName("savedPresetList")
        self.entries.setAccessibleName("Saved preset names")
        for preset in presets:
            item = QListWidgetItem(preset.name)
            item.setData(Qt.ItemDataRole.UserRole, preset.id)
            self.entries.addItem(item)
        layout.addWidget(self.entries, 1)
        self.summary = QLabel()
        self.summary.setObjectName("savedPresetSummary")
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Open | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.setObjectName("savedPresetButtons")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        by_id = {preset.id: preset for preset in presets}

        def selected(item, previous=None):
            if item is None:
                self.buttons.button(QDialogButtonBox.StandardButton.Open).setEnabled(False)
                return
            preset = by_id[item.data(Qt.ItemDataRole.UserRole)]
            length = (f"{preset.duration_seconds:g} s exact" if preset.duration_seconds is not None
                      else f"Source duration, {preset.min_duration:g} to {preset.max_duration:g} s")
            self.summary.setText(f"{preset.width} × {preset.height} · {preset.fps:g} fps · {length}\n"
                                 f"AAC · {preset.channels} channel(s) · {preset.sample_rate:,} Hz · maximum {preset.max_peak_dbfs:g} dBFS\n"
                                 f"{'Matching plain SRT required' if preset.require_captions else 'Captions optional'} · {preset.fit} · H.264 CRF {preset.crf}")
            self.buttons.button(QDialogButtonBox.StandardButton.Open).setEnabled(True)

        self.entries.currentItemChanged.connect(selected)
        self.entries.itemDoubleClicked.connect(lambda item: self.accept())
        self.entries.setCurrentRow(0)

    def selected_id(self):
        item = self.entries.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item is not None else None




class MainWindow(QMainWindow):
    def __init__(self, project_dir: Path | str | None = None, source_folder: Path | str | None = None):
        super().__init__()
        from .core import default_presets

        self.setWindowTitle("Magic Encoder by Magic Hour")
        self.setMinimumSize(1060, 700)
        screen = self.screen()
        available = screen.availableGeometry() if screen else None
        self.resize(min(1390, max(1060, available.width() - 24)) if available else 1390,
                    min(910, max(700, available.height() - 48)) if available else 910)
        self.presets = default_presets()
        self.session = None
        self._jobs: list[dict] = []
        self._worker: WorkThread | None = None
        self._busy = ""
        self._closing = False
        self._adjustments: dict = {}
        self._source = Path(source_folder).expanduser() if source_folder else None
        self._project = Path(project_dir).expanduser() if project_dir else None
        self._preview_process: QProcess | None = None
        self._fix_preview_process: QProcess | None = None
        self._retiring_preview_processes: set[QProcess] = set()
        self._preview_key = ""
        self._after_work = None
        self._work_result = None
        self._has_work_result = False
        self._work_cancelled = False
        self._reinspect_job_id: str | None = None
        self._build()
        self.setStyleSheet(STYLE)
        self._refresh_presets()
        self.refresh_jobs()
        if self._project:
            self.project_path.setText(str(self._project))
            QTimer.singleShot(0, self.open_project_path)
        if self._source:
            self.source_path.setText(str(self._source))

    def _build(self):
        root = QWidget()
        root_layout = QVBoxLayout(root)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)
        header = QFrame()
        header.setObjectName("header")
        top = QHBoxLayout(header)
        top.setContentsMargins(24, 17, 24, 17)
        logo = QLabel("▰")
        logo.setStyleSheet("color:#87e8c2;font-size:35px;background:transparent;")
        top.addWidget(logo)
        brand_box = QVBoxLayout()
        brand_box.setSpacing(0)
        brand = QLabel("Magic Encoder")
        brand.setObjectName("brand")
        sub = QLabel("by Magic Hour")
        sub.setObjectName("muted")
        brand_box.addWidget(brand)
        brand_box.addWidget(sub)
        top.addLayout(brand_box)
        top.addStretch()
        summary = QLabel("Check the folder. Fix the batch. Deliver with proof.")
        summary.setObjectName("muted")
        top.addWidget(summary)
        local = QLabel("LOCAL · NO ACCOUNT")
        local.setObjectName("badge")
        top.addWidget(local)
        root_layout.addWidget(header)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(280)
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(19, 22, 19, 18)
        side.setSpacing(12)
        side.addWidget(self._section("01  SOURCE FILES"))
        self.source_path = QLineEdit()
        self.source_path.setPlaceholderText("Choose a folder of media")
        self.source_path.setObjectName("sourcePath")
        self.source_path.setToolTip("Local media only. Originals are preserved.")
        self.source_path.returnPressed.connect(self.import_source)
        side.addWidget(self.source_path)
        self.import_button = self._button("Import folder…", self.choose_source, "importFolder")
        side.addWidget(self.import_button)
        original_note = QLabel("Original files stay in place. No uploads.")
        original_note.setObjectName("muted")
        original_note.setWordWrap(True)
        side.addWidget(original_note)
        side.addSpacing(9)
        side.addWidget(self._section("02  DELIVERY PRESETS"))
        self.preset_box = QVBoxLayout()
        self.preset_box.setSpacing(9)
        self.preset_checks = []
        self.preset_labels = []
        self.preset_edits = []
        self.preset_actions = []
        for index, _ in enumerate(self.presets):
            card = QFrame()
            card.setObjectName("card")
            cl = QVBoxLayout(card)
            cl.setContentsMargins(11, 11, 11, 11)
            cl.setSpacing(7)
            check = QCheckBox()
            check.setChecked(True)
            check.setObjectName(f"presetEnabled{index}")
            check.toggled.connect(self._controls)
            cl.addWidget(check)
            caption = QLabel()
            caption.setObjectName("muted")
            caption.setWordWrap(True)
            cl.addWidget(caption)
            edit = QToolButton()
            edit.setObjectName("quiet")
            edit.setProperty("actionName", f"editPreset{index}")
            edit.setAccessibleName(f"editPreset{index}")
            edit.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            edit.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
            menu = QMenu(edit)
            menu.setObjectName(f"presetMenu{index}")
            for label, name, handler in (
                ("Edit import preset…", "editImportPreset", self.edit_preset),
                ("Save as preset…", "savePreset", self.save_import_preset),
                ("Use saved preset…", "useSavedPreset", self.use_saved_preset),
                ("Load preset file…", "loadPresetFile", self.load_import_preset),
                ("Export preset file…", "exportPresetFile", self.export_import_preset),
            ):
                action = QAction(label, edit)
                action.setObjectName(f"{name}{index}")
                action.triggered.connect(lambda checked=False, i=index, call=handler: call(i))
                menu.addAction(action)
                self.preset_actions.append(action)
            edit.setMenu(menu)
            edit.setDefaultAction(menu.actions()[0])
            edit.setToolTip("Changes apply to future imports. Use Edit selected requirements to change a queued output.")
            cl.addWidget(edit)
            self.preset_box.addWidget(card)
            self.preset_checks.append(check)
            self.preset_labels.append(caption)
            self.preset_edits.append(edit)
        side.addLayout(self.preset_box)
        side.addSpacing(9)
        side.addWidget(self._section("03  DESTINATION PROJECT"))
        self.project_path = QLineEdit()
        self.project_path.setObjectName("projectPath")
        self.project_path.setPlaceholderText("New local project folder")
        side.addWidget(self.project_path)
        destinations = QHBoxLayout()
        self.destination_button = self._button("Choose…", self.choose_destination, "chooseDestination", quiet=True)
        self.open_project_button = self._button("Resume…", self.choose_project, "resumeProject", quiet=True)
        destinations.addWidget(self.destination_button)
        destinations.addWidget(self.open_project_button)
        side.addLayout(destinations)
        note = QLabel("The project keeps the queue, checked outputs and delivery manifest together.")
        note.setObjectName("muted")
        note.setWordWrap(True)
        side.addWidget(note)
        side.addStretch()
        self.adjustment_button = self._button("Load reviewed adjustments…", self.load_adjustments, "loadAdjustments", quiet=True)
        self.adjustment_button.setToolTip("Load explicit per-file choices and caption timing references from local JSON.")
        side.addWidget(self.adjustment_button)
        self.adjustment_note = QLabel("No timing references loaded")
        self.adjustment_note.setTextFormat(Qt.TextFormat.PlainText)
        self.adjustment_note.setObjectName("muted")
        self.adjustment_note.setWordWrap(True)
        side.addWidget(self.adjustment_note)
        side.addSpacing(8)
        self.about_button = self._button("About & open-source licenses", self.show_about, "about", quiet=True)
        side.addWidget(self.about_button)
        self.sidebar_scroll = QScrollArea()
        self.sidebar_scroll.setObjectName("sidebarScroll")
        self.sidebar_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.sidebar_scroll.setFixedWidth(280)
        self.sidebar_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.sidebar_scroll.setWidgetResizable(True)
        self.sidebar_scroll.setWidget(sidebar)
        body.addWidget(self.sidebar_scroll)

        workspace = QWidget()
        main = QVBoxLayout(workspace)
        main.setContentsMargins(22, 18, 22, 15)
        main.setSpacing(12)
        queue_header = QHBoxLayout()
        title = QLabel("Batch queue")
        title.setStyleSheet("font-size:20px;font-weight:700;")
        queue_header.addWidget(title)
        queue_header.addStretch()
        self.queue_summary = QLabel("Choose a source folder to begin")
        self.queue_summary.setObjectName("muted")
        queue_header.addWidget(self.queue_summary)
        main.addLayout(queue_header)

        tools = QHBoxLayout()
        self.approve_button = self._button("Approve all ready plans", self.approve_all, "approvePlans")
        self.approve_button.setToolTip("Approve every unblocked output in the queue, including rows outside the current view. Review its warnings and proposed fixes first.")
        tools.addWidget(self.approve_button)
        self.cancel_button = self._button("Cancel selected", self.cancel_selected, "cancelSelected", quiet=True)
        self.retry_button = self._button("Retry selected", self.retry_selected, "retrySelected", quiet=True)
        tools.addWidget(self.cancel_button)
        tools.addWidget(self.retry_button)
        tools.addStretch()
        self.pause_button = self._button("Stop after file", self.stop_after_current, "stopAfterFile", quiet=True)
        self.start_button = self._button("Start queue  ▶", self.start_queue, "startQueue", primary=True)
        tools.addWidget(self.pause_button)
        tools.addWidget(self.start_button)
        main.addLayout(tools)

        selected_actions = QHBoxLayout()
        self.edit_selected_button = self._button("Edit selected requirements…", self.edit_selected_requirements, "editSelectedRequirements", quiet=True)
        self.edit_selected_button.setToolTip("Change this queued output's delivery requirements. Review and approve the new plan again.")
        self.reinspect_button = self._button("Reinspect selected source", self.reinspect_selected, "reinspectSelectedSource", quiet=True)
        self.reinspect_button.setToolTip("After repairing a source or sidecar, inspect it again in this same queue row. Saved choices and requirements are retained; approval is cleared.")
        selected_actions.addWidget(self.edit_selected_button)
        selected_actions.addWidget(self.reinspect_button)
        selected_actions.addStretch()
        main.addLayout(selected_actions)

        vertical = QSplitter(Qt.Orientation.Vertical)
        self.table = QTableWidget(0, 6)
        self.table.setObjectName("queueTable")
        self.table.setHorizontalHeaderLabels(["Source file", "Preset / output", "Preflight", "Status", "Progress", "Output"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(53)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        for col in (2, 3, 4, 5):
            self.table.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        self.table.itemSelectionChanged.connect(self.show_selected)
        self.table.cellDoubleClicked.connect(lambda row, col: self.open_selected_output() if col == 5 else self.show_selected())
        vertical.addWidget(self.table)

        self.tabs = QTabWidget()
        self.tabs.setObjectName("detailsTabs")
        details = QWidget()
        dl = QHBoxLayout(details)
        dl.setContentsMargins(0, 10, 0, 0)
        dl.setSpacing(16)
        preview_column = QVBoxLayout()
        preview_images = QHBoxLayout()
        preview_images.setSpacing(8)
        source_image = QVBoxLayout()
        self.preview = QLabel("Select a file\nto inspect its source")
        self.preview.setObjectName("preview")
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setFixedSize(160, 180)
        self.preview.setWordWrap(True)
        source_image.addWidget(self.preview)
        self.preview_label = QLabel("Source preview")
        self.preview_label.setObjectName("muted")
        source_image.addWidget(self.preview_label)
        preview_images.addLayout(source_image)
        fix_image = QVBoxLayout()
        self.fix_preview = QLabel("Proposed output\nappears after inspection")
        self.fix_preview.setObjectName("preview")
        self.fix_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.fix_preview.setFixedSize(160, 180)
        self.fix_preview.setWordWrap(True)
        fix_image.addWidget(self.fix_preview)
        self.fix_preview_label = QLabel("Proposed output")
        self.fix_preview_label.setObjectName("muted")
        fix_image.addWidget(self.fix_preview_label)
        preview_images.addLayout(fix_image)
        preview_column.addLayout(preview_images)
        self.open_source_button = self._button("Open original", self.open_selected_source, "openOriginal", quiet=True)
        preview_column.addWidget(self.open_source_button)
        preview_column.addStretch()
        dl.addLayout(preview_column)
        facts_column = QVBoxLayout()
        self.selection_title = QLabel("Preflight and proposed fixes")
        self.selection_title.setTextFormat(Qt.TextFormat.PlainText)
        self.selection_title.setWordWrap(True)
        self.selection_title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.selection_title.setStyleSheet("font-size:15px;font-weight:700;")
        facts_column.addWidget(self.selection_title)
        self.facts = QPlainTextEdit()
        self.facts.setObjectName("fileFacts")
        self.facts.setReadOnly(True)
        self.facts.setPlaceholderText("Import a folder. Each file is inspected before it joins the queue.")
        self.facts.setMinimumHeight(110)
        facts_column.addWidget(self.facts)
        self.plan = QPlainTextEdit()
        self.plan.setObjectName("fixPlan")
        self.plan.setReadOnly(True)
        self.plan.setPlaceholderText("Blockers, warnings and proposed changes appear here.")
        facts_column.addWidget(self.plan)
        dl.addLayout(facts_column, 1)
        self.inspection_scroll = QScrollArea()
        self.inspection_scroll.setObjectName("inspectionScroll")
        self.inspection_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.inspection_scroll.setWidgetResizable(True)
        self.inspection_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.inspection_scroll.setWidget(details)
        self.tabs.addTab(self.inspection_scroll, "File inspection")

        choices = QWidget()
        choice_layout = QVBoxLayout(choices)
        choice_layout.setContentsMargins(3, 13, 3, 3)
        caution = QLabel("Choices apply to the selected output. Review the source before overriding rotation or caption timing.")
        caution.setObjectName("muted")
        caution.setWordWrap(True)
        choice_layout.addWidget(caution)
        form = QFormLayout()
        self.rotation = QComboBox()
        self.rotation.addItem("Use source display rotation", None)
        for angle in (0, 90, 180, 270):
            self.rotation.addItem(f"Interpret source as {angle}°", angle)
        form.addRow("Rotation", self.rotation)
        self.caption_offset = QSpinBox()
        self.caption_offset.setRange(-3600000, 3600000)
        self.caption_offset.setSingleStep(100)
        self.caption_offset.setSuffix(" ms")
        form.addRow("Shift SRT cue timing", self.caption_offset)
        self.trim_captions = QCheckBox("Trim captions to the output range")
        self.trim_captions.setToolTip("An explicit choice. Removed or shortened cue timing is recorded in the plan.")
        form.addRow("Caption bounds", self.trim_captions)
        self.accept_clipped = QCheckBox("Accept existing source distortion, retain a warning")
        self.accept_clipped.setToolTip("Reducing peak level cannot restore audio detail lost to source clipping.")
        form.addRow("Clipped audio", self.accept_clipped)
        self.captions_reviewed = QCheckBox("I checked caption meaning and timing against the source")
        form.addRow("Manual caption review", self.captions_reviewed)
        self.caption_reference = QLineEdit()
        self.caption_reference.setPlaceholderText("Describe the timing reference or completed visual review")
        form.addRow("Review reference", self.caption_reference)
        choice_layout.addLayout(form)
        choice_actions = QHBoxLayout()
        self.apply_choices_button = self._button("Update selected plan", self.apply_choices, "updateSelectedPlan")
        self.approve_selected_button = self._button("Approve selected plan", self.approve_selected, "approveSelectedPlan", primary=True)
        choice_actions.addWidget(self.apply_choices_button)
        choice_actions.addWidget(self.approve_selected_button)
        choice_actions.addStretch()
        choice_layout.addLayout(choice_actions)
        self.choice_reference = QLabel("No caption timing reference supplied. Semantic sync remains unverified.")
        self.choice_reference.setTextFormat(Qt.TextFormat.PlainText)
        self.choice_reference.setObjectName("muted")
        self.choice_reference.setWordWrap(True)
        choice_layout.addWidget(self.choice_reference)
        choice_layout.addStretch()
        self.choices_scroll = QScrollArea()
        self.choices_scroll.setObjectName("reviewChoicesScroll")
        self.choices_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.choices_scroll.setWidgetResizable(True)
        self.choices_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.choices_scroll.setWidget(choices)
        self.tabs.addTab(self.choices_scroll, "Review choices")

        output = QWidget()
        ol = QVBoxLayout(output)
        ol.setContentsMargins(0, 10, 0, 0)
        self.output_report = QPlainTextEdit()
        self.output_report.setObjectName("outputReport")
        self.output_report.setReadOnly(True)
        self.output_report.setPlaceholderText("Actual output checks and a delivery manifest appear after export.")
        ol.addWidget(self.output_report)
        output_actions = QHBoxLayout()
        self.verify_button = self._button("Check exported files again", self.verify_delivery, "verifyDelivery")
        self.package_button = QToolButton()
        self.package_button.setObjectName("primary")
        self.package_button.setProperty("actionName", "packageDelivery")
        self.package_button.setAccessibleName("packageDelivery")
        self.package_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.package_button.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        package_action = QAction("Create delivery ZIP", self.package_button)
        package_action.triggered.connect(lambda: self.package_delivery())
        self.package_button.setDefaultAction(package_action)
        package_menu = QMenu(self.package_button)
        package_menu.setObjectName("packageDeliveryMenu")
        current_only = package_menu.addAction("Create ZIP of current verified outputs only…")
        current_only.setObjectName("packageCurrentOutputsOnly")
        current_only.triggered.connect(lambda: self.package_delivery(current_outputs_only=True))
        self.package_button.setMenu(package_menu)
        self.open_output_button = self._button("Open output folder", self.open_output_folder, "openOutputFolder", quiet=True)
        output_actions.addWidget(self.verify_button)
        output_actions.addStretch()
        output_actions.addWidget(self.open_output_button)
        output_actions.addWidget(self.package_button)
        ol.addLayout(output_actions)
        self.tabs.addTab(output, "Checked delivery")

        self.activity = QPlainTextEdit()
        self.activity.setObjectName("activityLog")
        self.activity.setReadOnly(True)
        self.activity.setMaximumBlockCount(300)
        self.activity.setPlaceholderText("Queue activity stays on this computer.")
        self.tabs.addTab(self.activity, "Activity")
        vertical.addWidget(self.tabs)
        vertical.setSizes([340, 310])
        vertical.setStretchFactor(0, 3)
        vertical.setStretchFactor(1, 2)
        vertical.handle(1).setToolTip("Drag to resize the queue and inspection details. Scroll the details to reach every control.")
        main.addWidget(vertical, 1)
        self.overall = QProgressBar()
        self.overall.setObjectName("overallProgress")
        self.overall.setRange(0, 1000)
        self.overall.setValue(0)
        self.overall.setFormat("Ready to import")
        main.addWidget(self.overall)
        footer = QLabel("Originals preserved · safe retry · verified outputs · local delivery manifest")
        footer.setObjectName("muted")
        main.addWidget(footer)
        body.addWidget(workspace, 1)
        root_layout.addLayout(body, 1)
        self.setCentralWidget(root)
        self.statusBar().showMessage("Choose a source folder and destination project.")

    @staticmethod
    def _section(text):
        label = QLabel(text)
        label.setObjectName("section")
        return label

    def _button(self, text, slot, name, primary=False, quiet=False):
        button = QPushButton(text)
        button.setObjectName("primary" if primary else "quiet" if quiet else name)
        button.setProperty("actionName", name)
        button.setAccessibleName(name)
        button.clicked.connect(slot)
        return button

    def _refresh_presets(self):
        for index, preset in enumerate(self.presets):
            p = _preset_dict(preset)
            name = str(p.get("name", p.get("id", "Preset")))
            self.preset_checks[index].setText(name.replace("&", "&&"))
            self.preset_checks[index].setToolTip(name)
            exact = p.get("duration_seconds")
            duration = f"{exact:g} s" if exact is not None else "Source duration"
            self.preset_labels[index].setText(f"{p['width']} × {p['height']} · {p['fps']} fps\nH.264 / AAC · {duration}")

    def edit_preset(self, index):
        if self._busy:
            return
        dialog = PresetEditor(self.presets[index], self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.presets[index] = dialog.value
            self._refresh_presets()
            self.log("Preset updated. Existing queued outputs keep their inspected preset snapshot.")

    def _activate_import_preset(self, index, preset):
        from .core import EncoderError
        if any(other.id == preset.id for position, other in enumerate(self.presets) if position != index):
            raise EncoderError("The other output already uses this preset. Save a named copy for a distinct destination.")
        self.presets[index] = preset
        self._refresh_presets()
        self.log("Preset loaded for future imports. Existing queued outputs keep their reviewed settings.")

    def save_import_preset(self, index):
        from .presets import PresetLibrary
        if self._busy:
            return
        dialog = QInputDialog(self)
        dialog.setObjectName("savePresetNameDialog")
        dialog.setWindowTitle("Save as preset")
        dialog.setLabelText("Preset name")
        dialog.setTextValue(self.presets[index].name)
        dialog.setOkButtonText("Save preset")
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            saved = PresetLibrary().save_copy(self.presets[index], dialog.textValue())
            self._activate_import_preset(index, saved)
            self.log("Preset saved. You can use it in another project.")
        except Exception as exc:
            self.error("Could not save preset", str(exc))

    def use_saved_preset(self, index):
        from .presets import PresetLibrary
        if self._busy:
            return
        try:
            library = PresetLibrary()
            presets = library.list()
            if not presets:
                self.error("No saved presets", "Save a named preset from an output card, or import a Magic Encoder preset with the local CLI.")
                return
            dialog = SavedPresetChooser(presets, self)
            if dialog.exec() == QDialog.DialogCode.Accepted:
                self._activate_import_preset(index, library.get(dialog.selected_id()))
        except Exception as exc:
            self.error("Could not load preset", str(exc))

    def load_import_preset(self, index):
        from .presets import load_preset_file
        if self._busy:
            return
        filename, _ = QFileDialog.getOpenFileName(self, "Load Magic Encoder preset", str(Path.home()), "Magic Encoder presets (*.magic-preset.json);;JSON files (*.json)")
        if filename:
            try:
                self._activate_import_preset(index, load_preset_file(Path(filename)))
            except Exception as exc:
                self.error("Could not load preset", str(exc))

    def export_import_preset(self, index):
        from .presets import SUFFIX, export_preset_file
        if self._busy:
            return
        initial = str(Path.home() / (self.presets[index].id + SUFFIX))
        filename, _ = QFileDialog.getSaveFileName(self, "Export Magic Encoder preset", initial,
                                               "Magic Encoder presets (*.magic-preset.json);;JSON files (*.json)",
                                               options=QFileDialog.Option.DontConfirmOverwrite)
        if filename:
            try:
                path = export_preset_file(Path(filename), self.presets[index])
                self.log(f"Preset file saved: {path}")
            except Exception as exc:
                self.error("Could not export preset", str(exc))

    def edit_selected_requirements(self):
        from .core import Preset

        job = self.selected_job()
        if not job or self._busy:
            return
        dialog = PresetEditor(Preset.from_dict(job["preset"]), self)
        dialog.setWindowTitle("Edit selected queued output requirements")
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._start_work(
                "Updating selected requirements",
                lambda emit: self.session.update_preset(job["id"], dialog.value),
                lambda result: self.log("Selected output requirements updated. Review its new proposed fixes and approve again."),
            )

    def reinspect_selected(self):
        job = self.selected_job()
        if not job or self._busy:
            return
        self._reinspect_job_id = job["id"]
        self._start_work(
            "Reinspecting selected source",
            lambda emit: self.session.reinspect_job(job["id"], on_event=emit),
            lambda result: self.log("Source reinspected in the same queue row. Review its new observations and approve again."),
        )

    def choose_source(self):
        initial = self.source_path.text().strip() or str(Path.home())
        selected = QFileDialog.getExistingDirectory(self, "Import local source folder", initial)
        if selected:
            self.source_path.setText(selected)
            self.import_source()

    def choose_destination(self):
        parent = QFileDialog.getExistingDirectory(self, "Choose the parent folder for a new project", self.project_path.text() or str(Path.home()))
        if parent:
            stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
            self.project_path.setText(str(Path(parent) / f"Magic Encoder {stamp}"))

    def choose_project(self):
        selected = QFileDialog.getExistingDirectory(self, "Resume an existing Magic Encoder project", self.project_path.text() or str(Path.home()))
        if selected:
            self.project_path.setText(selected)
            self.open_project_path()

    def open_project_path(self):
        from .core import EncoderSession

        if self._busy:
            return
        path = Path(self.project_path.text()).expanduser()
        try:
            if self.session:
                self.session.close()
            self.session = EncoderSession(path)
            self._project = path.resolve()
            self.project_path.setText(str(self._project))
            self.log(f"Opened local project: {self._project}")
            self.refresh_jobs()
        except Exception as exc:
            self.session = None
            self.error("Could not open project", str(exc))

    def import_source(self):
        source = Path(self.source_path.text().strip()).expanduser()
        if not source.is_dir():
            self.error("Choose a source folder", "The source must be an existing local folder.")
            return
        selected = [p for p, check in zip(self.presets, self.preset_checks) if check.isChecked()]
        if not selected:
            self.error("Choose a preset", "Select at least one delivery preset.")
            return
        if len({preset.id for preset in selected}) != len(selected):
            self.error("Choose distinct presets", "Use a distinct preset ID for each destination.")
            return
        if not self.project_path.text().strip():
            # A visible explicit local destination, beside the source rather than inside it.
            stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
            self.project_path.setText(str(source.parent / f"Magic Encoder {stamp}"))
        desired = Path(self.project_path.text()).expanduser().resolve()
        if not self.session or self._project != desired:
            self.open_project_path()
        if not self.session:
            return
        self._source = source.resolve()
        self.source_path.setText(str(self._source))
        self.table.setFocus(Qt.FocusReason.OtherFocusReason)
        self._start_work(
            "Inspecting source files", lambda emit: self.session.import_folder(self._source, selected, adjustments=self._adjustments or None, on_event=emit),
            lambda result: self.log(f"Import finished. {len(result) if isinstance(result, list) else 'All'} outputs inspected."),
        )

    def load_adjustments(self):
        from .core import _validate_adjustments

        if self._busy:
            return
        filename, _ = QFileDialog.getOpenFileName(self, "Load reviewed per-file adjustments", self.source_path.text() or str(Path.home()), "JSON files (*.json)")
        if not filename:
            return
        try:
            path = Path(filename)
            if path.stat().st_size > 1_000_000:
                raise ValueError("Adjustment files must be smaller than 1 MB.")
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or not all(isinstance(v, dict) for v in data.values()):
                raise ValueError("Expected a JSON object mapping relative source names to choices.")
            # Reject every invalid value before changing the cached import
            # choices or any queued row. A later invalid entry must not leave
            # the first selected source with partially applied choices.
            data = {key: _validate_adjustments(value) for key, value in data.items()}
            updates = []
            for job in self.session.jobs() if self.session else []:
                if job["status"] in ("complete", "running", "checking", "committing", "inspecting"):
                    continue
                keys = [job.get("source_relative", ""), job.get("source_name", "")]
                if self._source:
                    try:
                        keys.append(str(Path(job["source_path"]).relative_to(self._source)))
                    except ValueError:
                        pass
                changes = next((data[key] for key in keys if key in data), None)
                if changes is not None:
                    updates.append((job["id"], _validate_adjustments({**(job.get("adjustments") or {}), **changes})))
            self._adjustments = data
            self.adjustment_note.setText(f"{len(data)} reviewed file choices loaded\n{path.name}")
            self.log(f"Loaded explicit reviewed choices: {path.name} ({len(data)} files).")
            if self.session and self._jobs:
                def apply(emit):
                    count = 0
                    for job_id, choices in updates:
                        self.session.update_job(job_id, choices)
                        count += 1
                    return count
                self._start_work("Updating reviewed choices", apply, lambda count: self.log(f"Updated {count} queued output plans. Approval remains explicit."))
        except Exception as exc:
            self.error("Could not load adjustments", str(exc))

    def _start_work(self, label, call, on_done=None):
        if self._busy:
            return
        self._busy = label
        self._after_work = on_done
        self._work_result = None
        self._has_work_result = False
        self._work_cancelled = False
        self.statusBar().showMessage(f"{label}…")
        self.log(f"{label}.")
        self._controls()
        worker = WorkThread(call, self)
        self._worker = worker
        worker.event.connect(self.on_event)
        worker.result.connect(self._receive_work_result)
        worker.failed.connect(lambda message: self.error(label, message))
        worker.cancelled.connect(self._work_was_cancelled)
        worker.finished.connect(self._work_finished)
        worker.finished.connect(worker.deleteLater)
        worker.start()

    def _receive_work_result(self, result):
        self._work_result = result
        self._has_work_result = True

    def _work_was_cancelled(self, message):
        self._work_cancelled = True
        self.log(message)
        self.statusBar().showMessage(message)

    def _work_finished(self):
        self._busy = ""
        self._worker = None
        self._reinspect_job_id = None
        self.refresh_jobs()
        after_work, result, has_result = self._after_work, self._work_result, self._has_work_result
        self._after_work = None
        self._work_result = None
        self._has_work_result = False
        if has_result and after_work:
            after_work(result)
        self.statusBar().showMessage("Operation cancelled. The saved queue and completed outputs are preserved." if self._work_cancelled else "Queue saved locally. Select an output to review its checks.")
        if self._closing:
            self.close()

    def on_event(self, event):
        job_id = event.get("job_id")
        for row, job in enumerate(self._jobs):
            if job.get("id") == job_id:
                for key in ("status", "progress"):
                    if key in event:
                        job[key] = event[key]
                self._paint_row(row, job)
                break
        message = event.get("message")
        if message:
            self.statusBar().showMessage(str(message))
            if event.get("status") not in ("running", "inspecting") or not event.get("progress"):
                self.log(str(message))
        self._update_summary()
        self._controls()

    def selected_job(self):
        row = self.table.currentRow()
        return self._jobs[row] if 0 <= row < len(self._jobs) else None

    def refresh_jobs(self):
        selected = self.selected_job()
        selected_id = selected.get("id") if selected else None
        try:
            self._jobs = self.session.jobs() if self.session else []
        except Exception as exc:
            self.error("Could not read queue", str(exc))
            self._jobs = []
        # Filling a visible table cell by cell otherwise forces repeated
        # synchronous paints and resize calculations for the same batch.
        updates_enabled = self.table.updatesEnabled()
        signals_blocked = self.table.blockSignals(True)
        self.table.setUpdatesEnabled(False)
        try:
            self.table.setRowCount(len(self._jobs))
            for row, job in enumerate(self._jobs):
                self._paint_row(row, job)
            if self._jobs:
                row = next((i for i, j in enumerate(self._jobs) if j.get("id") == selected_id), 0)
                self.table.selectRow(row)
        finally:
            self.table.blockSignals(signals_blocked)
            self.table.setUpdatesEnabled(updates_enabled)
        self._update_summary()
        self.show_selected()
        self._controls()

    def _paint_row(self, row, job):
        preset = job.get("preset") or {}
        plan = job.get("plan") or {}
        issues = plan.get("issues") or []
        blockers = plan.get("blockers") or [i for i in issues if i.get("severity") == "blocker"]
        warnings = plan.get("warnings") or [i for i in issues if i.get("severity") == "warning"]
        status = str(job.get("status", "pending"))
        check = f"{len(blockers)} blocker{'s' if len(blockers) != 1 else ''}" if blockers else f"{len(warnings)} warning{'s' if len(warnings) != 1 else ''}" if warnings else "No blockers"
        if status == "complete":
            check = "Checked" if not warnings else f"Checked · {len(warnings)} warnings"
        facts = f"{preset.get('width', '?')}×{preset.get('height', '?')} / {preset.get('fps', '?')}"
        status_label = "Review needed" if status == "pending" and not job.get("approved") else status.capitalize()
        cells = [str(job.get("source_name") or Path(job.get("source_path", "")).name), f"{preset.get('name', job.get('target', 'Output'))}\n{facts}", check, status_label, "", "Open ↗" if status == "complete" else "Pending"]
        for col, text in enumerate(cells):
            if col == 4:
                continue
            item = self.table.item(row, col)
            if item is None:
                item = QTableWidgetItem()
                self.table.setItem(row, col, item)
            item.setText(text)
            item.setData(Qt.ItemDataRole.UserRole, job.get("id"))
            if col == 2:
                item.setForeground(QColor("#ffb9a1" if blockers else "#edcd87" if warnings else "#9ce4c5"))
            elif col == 3:
                item.setForeground(QColor({"complete": "#95ecc7", "failed": "#ff9b9b", "blocked": "#f3c47a", "cancelled": "#9cabc4", "running": "#9dd4ff"}.get(status, "#c2cde0")))
            item.setToolTip(str(job.get("source_path") or text) if col == 0 else str(job.get("error") or job.get("output") or text))
        progress = self.table.cellWidget(row, 4)
        if not isinstance(progress, QProgressBar):
            progress = QProgressBar()
            progress.setRange(0, 1000)
            progress.setFixedWidth(100)
            self.table.setCellWidget(row, 4, progress)
        value = float(job.get("progress") or 0)
        if value > 1:
            value /= 100
        if status == "complete":
            value = 1
        progress.setValue(max(0, min(1000, int(value * 1000))))
        progress.setFormat(f"{value:.0%}")

    def _update_summary(self):
        total = len(self._jobs)
        complete = sum(j.get("status") == "complete" for j in self._jobs)
        blocked = sum(j.get("status") == "blocked" for j in self._jobs)
        running = sum(j.get("status") == "running" for j in self._jobs)
        failed = sum(j.get("status") == "failed" for j in self._jobs)
        if not total:
            self.queue_summary.setText("Choose a source folder to begin")
            self.overall.setValue(0)
            self.overall.setFormat("Ready to import")
            return
        self.queue_summary.setText(f"{total} outputs · {complete} complete · {blocked} blocked" + (f" · {failed} failed" if failed else ""))
        value = 0
        for job in self._jobs:
            p = float(job.get("progress") or 0)
            value += 1 if job.get("status") == "complete" else (p / 100 if p > 1 else p)
        self.overall.setValue(int(1000 * value / total))
        self.overall.setFormat(f"{complete} of {total} checked outputs" + (" · encoding" if running else ""))

    def show_selected(self):
        job = self.selected_job()
        if not job:
            self.selection_title.setText("Preflight and proposed fixes")
            self.selection_title.setToolTip("")
            self.selection_title.setAccessibleName("Preflight and proposed fixes")
            self.facts.clear()
            self.plan.clear()
            self._controls()
            return
        source_name = str(job.get("source_name", "Selected output"))
        self.selection_title.setText(source_name)
        self.selection_title.setToolTip(str(job.get("source_path") or source_name))
        self.selection_title.setAccessibleName(source_name)
        inspection = job.get("inspection") or {}
        preset = job.get("preset") or {}
        source_facts = []
        video = inspection.get("video") or {}
        audio = inspection.get("audio") or {}
        if video:
            source_facts.append(f"Video: {video.get('codec', '?')} · {video.get('width', '?')} × {video.get('height', '?')} · {video.get('pix_fmt', '?')}")
            if video.get("constant_fps"):
                timing = f"{_number(video.get('measured_fps'))} fps constant"
            else:
                minimum = video.get("min_frame_delta")
                maximum = video.get("max_frame_delta")
                if minimum is not None and maximum is not None:
                    timing = f"variable · frame steps {_number(minimum * 1000, 2)}–{_number(maximum * 1000, 2)} ms"
                else:
                    timing = "variable frame timing"
            source_facts.append(f"Timing: {timing} · rotation {_number(video.get('rotation', 0), 1)}°")
        if audio:
            peak = audio.get("sample_peak_dbfs")
            source_facts.append(f"Audio: {audio.get('codec', '?')} · {audio.get('sample_rate', '?')} Hz · {audio.get('channels', '?')} channels · peak {_number(peak, 2)} dBFS")
        for key in ("width", "height", "display_width", "display_height", "rotation", "rotation_degrees", "duration", "duration_seconds", "fps", "avg_frame_rate", "variable_fps", "sample_rate", "channels", "peak_dbfs", "sample_peak_dbfs"):
            if key in inspection:
                value = inspection[key]
                source_facts.append(f"{key.replace('_', ' ').capitalize()}: {_number(value) if isinstance(value, (float, int)) else _text(value)}")
        if not source_facts:
            source_facts.append(_text(inspection))
        target = f"Target: {preset.get('width', '?')} × {preset.get('height', '?')} · {preset.get('fps', '?')} fps · H.264 / AAC"
        self.facts.setPlainText(target + "\n\nSOURCE\n" + "\n".join(source_facts))
        plan = job.get("plan") or {}
        issues = plan.get("issues") or []
        lines = []
        for title, keys in (("BLOCKERS", ("blockers",)), ("WARNINGS", ("warnings",)), ("PROPOSED FIXES", ("fixes", "actions", "transforms"))):
            values = next((plan[k] for k in keys if plan.get(k)), [])
            if not values and title in ("BLOCKERS", "WARNINGS"):
                severity = "blocker" if title == "BLOCKERS" else "warning"
                values = [i for i in issues if i.get("severity") == severity]
            if values:
                lines.append(title)
                if isinstance(values, dict):
                    lines.extend(f"• {key}: {_issue_text(value)}" for key, value in values.items())
                elif isinstance(values, list):
                    lines.extend(f"• {_issue_text(value)}" for value in values)
                else:
                    lines.append(_text(values))
                lines.append("")
        for key in ("method", "mode", "video_mode", "audio_mode", "copy", "approved"):
            if key in plan:
                lines.append(f"{key.replace('_', ' ').capitalize()}: {_text(plan[key])}")
        if job.get("error"):
            lines.append("ERROR\n" + str(job["error"]))
        lines.append("\nApproval: " + ("selected plan approved" if job.get("approved") else "review and approve before export"))
        self.plan.setPlainText("\n".join(lines) or _text(plan) or "No plan available.")
        adjustments = job.get("adjustments") or {}
        rotation = adjustments.get("rotation_override")
        index = next((i for i in range(self.rotation.count()) if self.rotation.itemData(i) == rotation), 0)
        self.rotation.setCurrentIndex(index)
        self.caption_offset.setValue(int(adjustments.get("caption_offset_ms") or 0))
        self.trim_captions.setChecked(bool(adjustments.get("trim_captions")))
        self.accept_clipped.setChecked(bool(adjustments.get("accept_clipped")))
        self.captions_reviewed.setChecked(bool(adjustments.get("captions_reviewed")))
        reference = adjustments.get("caption_reference")
        self.caption_reference.setText(str(reference or ""))
        self.choice_reference.setText(f"Caption timing reference: {reference}" if reference else "No caption timing reference supplied. Semantic sync remains unverified.")
        output = job.get("output")
        output_data = {k: job[k] for k in ("status", "output", "postflight", "verification", "output_inspection", "output_hash", "error") if k in job}
        self.output_report.setPlainText(_text(output_data))
        preview_key = json.dumps({"job_id": job.get("id"), "adjustments": job.get("adjustments") or {},
                                  "preset": preset, "source_sha256": inspection.get("sha256"),
                                  "inspection_policy": inspection.get("policy_version")}, sort_keys=True, default=str)
        self._show_preview(str(job.get("source_path", "")), preview_key, job)
        self._controls()

    def _show_preview(self, path, key, job):
        from .core import SOURCE_DEMUXERS

        if self._preview_key == key:
            return
        self._preview_key = key
        previous = (self._preview_process, self._fix_preview_process)
        self._preview_process = self._fix_preview_process = None
        for process in previous:
            self._retire_preview(process)
        self.preview.setPixmap(QPixmap())
        self.preview.setText("Loading local preview…")
        self.fix_preview.setPixmap(QPixmap())
        self.fix_preview.setText("Rendering proposed fix…")
        if not path or not Path(path).is_file():
            self.preview.setText("Source unavailable")
            self.fix_preview.setText("Source unavailable")
            return
        try:
            tools = self.session.tools
            tool = tools.tool("ffmpeg")
            if not tools.launcher:
                raise RuntimeError("Protected preview launcher unavailable")
        except Exception as exc:
            self.preview.setText("Preview tool unavailable")
            self.fix_preview.setText("Preview tool unavailable")
            self.preview.setToolTip(str(exc))
            self.fix_preview.setToolTip(str(exc))
            return
        process = QProcess(self)
        self._preview_process = process
        process.setProcessChannelMode(QProcess.ProcessChannelMode.SeparateChannels)
        process.finished.connect(lambda code, exit_status, proc=process, selected=key: self._preview_finished(proc, selected))
        process.errorOccurred.connect(lambda error, proc=process, selected=key:
                                      self._preview_error(proc, selected, proposed=False))
        selected_index = (job.get("inspection") or {}).get("video", {}).get("index")
        selected_stream = f"0:{selected_index}" if selected_index is not None else "0:v:0"
        args = ["-nostdin", "-v", "error", "-threads", "2", "-filter_threads", "1", "-format_whitelist", SOURCE_DEMUXERS, "-protocol_whitelist", "file,pipe", "-ss", "0.8", "-i", path, "-map", selected_stream, "-frames:v", "1", "-threads", "1", "-vf", "scale=150:170:force_original_aspect_ratio=decrease", "-f", "image2pipe", "-vcodec", "ppm", "pipe:1"]
        self._start_owned_preview(process, tools, args)
        timeout = QTimer(process)
        timeout.setSingleShot(True)
        timeout.timeout.connect(process.kill)
        timeout.start(10000)
        try:
            from .core import video_filter

            filters = video_filter(job.get("plan") or {}, job.get("preset") or {}, job.get("inspection") or {})
            filters += ",scale=150:170:force_original_aspect_ratio=decrease"
        except Exception:
            self.fix_preview.setText("Fix preview unavailable\nReview the written plan")
            return
        fixed = QProcess(self)
        self._fix_preview_process = fixed
        fixed.setProcessChannelMode(QProcess.ProcessChannelMode.SeparateChannels)
        fixed.finished.connect(lambda code, exit_status, proc=fixed, selected=key: self._fix_preview_finished(proc, selected))
        fixed.errorOccurred.connect(lambda error, proc=fixed, selected=key:
                                    self._preview_error(proc, selected, proposed=True))
        rotation_option = f"-display_rotation:{selected_index}" if selected_index is not None else "-display_rotation:v:0"
        fix_args = ["-nostdin", "-v", "error", "-threads", "2", "-filter_threads", "1", "-format_whitelist", SOURCE_DEMUXERS, "-protocol_whitelist", "file,pipe", "-noautorotate", rotation_option, "0", "-ss", "0.8", "-i", path, "-map", selected_stream, "-frames:v", "1", "-threads", "1", "-vf", filters, "-f", "image2pipe", "-vcodec", "ppm", "pipe:1"]
        self._start_owned_preview(fixed, tools, fix_args)
        fix_timeout = QTimer(fixed)
        fix_timeout.setSingleShot(True)
        fix_timeout.timeout.connect(fixed.kill)
        fix_timeout.start(10000)

    @staticmethod
    def _start_owned_preview(process, tools, args):
        from .core import child_environment
        environment = QProcessEnvironment()
        for key, value in child_environment().items():
            environment.insert(key, value)
        process.setProcessEnvironment(environment)
        process.start(tools.launcher, ["--parent", str(os.getpid()), "--", tools.tool("ffmpeg"), *args])

    def _retire_preview(self, process):
        if process is None:
            return
        if process.state() == QProcess.ProcessState.NotRunning:
            process.deleteLater()
            return
        # kill() is asynchronous. Keep the QProcess alive until Qt has reaped
        # its child, including when the selection changes repeatedly before
        # the previous preview's finished signal reaches the event loop.
        self._retiring_preview_processes.add(process)
        process.finished.connect(lambda code, status, proc=process: self._preview_retired(proc))
        process.errorOccurred.connect(lambda error, proc=process: self._preview_retired(proc))
        process.kill()

    def _preview_retired(self, process):
        if process.state() != QProcess.ProcessState.NotRunning:
            return
        self._retiring_preview_processes.discard(process)
        process.deleteLater()

    def _preview_error(self, process, selected, *, proposed):
        active = self._fix_preview_process if proposed else self._preview_process
        if self._preview_key != selected or process is not active:
            return
        (self.fix_preview if proposed else self.preview).setText(
            "Fix preview unavailable" if proposed else "Preview unavailable")

    def _preview_finished(self, process, selected):
        if self._preview_key != selected or process is not self._preview_process:
            return
        image = QImage.fromData(bytes(process.readAllStandardOutput()), "PPM")
        if image.isNull():
            self.preview.setText("Preview unavailable\nOpen original to review")
        else:
            self.preview.setText("")
            self.preview.setPixmap(QPixmap.fromImage(image).scaled(self.preview.size(), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))

    def _fix_preview_finished(self, process, selected):
        if self._preview_key != selected or process is not self._fix_preview_process:
            return
        image = QImage.fromData(bytes(process.readAllStandardOutput()), "PPM")
        if image.isNull():
            self.fix_preview.setText("Fix preview unavailable\nReview the written plan")
        else:
            self.fix_preview.setText("")
            self.fix_preview.setPixmap(QPixmap.fromImage(image).scaled(self.fix_preview.size(), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))

    def _controls(self, *_):
        busy = bool(self._busy)
        job = self.selected_job()
        selected = bool(job)
        mutable = selected and job.get("status") not in ("complete", "running", "checking", "committing", "inspecting")
        complete = any(j.get("status") == "complete" for j in self._jobs)
        all_complete = bool(self._jobs) and all(j.get("status") == "complete" for j in self._jobs)
        for widget in [self.import_button, self.destination_button, self.open_project_button, self.source_path, self.project_path, self.adjustment_button, *self.preset_edits, *self.preset_checks]:
            widget.setEnabled(not busy)
        for action in self.preset_actions:
            action.setEnabled(not busy)
        self.start_button.setEnabled(not busy and bool(self.session) and any(j.get("status") == "pending" and j.get("approved") for j in self._jobs))
        self.approve_button.setEnabled(not busy and bool(self.session) and any(j.get("status") in ("pending", "blocked") for j in self._jobs))
        self.approve_selected_button.setEnabled(not busy and mutable and bool(self.session)
                                                and job.get("status") in ("pending", "blocked")
                                                and bool((job.get("plan") or {}).get("ready")))
        self.apply_choices_button.setEnabled(not busy and mutable and bool(self.session))
        self.edit_selected_button.setEnabled(not busy and mutable and bool(self.session))
        self.reinspect_button.setEnabled(not busy and mutable and bool(self.session))
        for widget in (self.rotation, self.caption_offset, self.trim_captions, self.accept_clipped, self.captions_reviewed, self.caption_reference):
            widget.setEnabled(not busy and mutable)
        self.cancel_button.setEnabled(selected and (job.get("status") in ("pending", "blocked", "running", "checking", "inspecting")
                                                    or job.get("id") == self._reinspect_job_id))
        self.retry_button.setEnabled(not busy and selected and job.get("status") in ("failed", "cancelled"))
        self.pause_button.setEnabled(self._busy == "Exporting queue")
        self.open_source_button.setEnabled(selected)
        self.open_output_button.setEnabled(bool(self._project))
        self.verify_button.setEnabled(not busy and complete and hasattr(self.session, "verify_delivery"))
        self.package_button.setEnabled(not busy and all_complete and hasattr(self.session, "package_zip"))

    def approve_all(self):
        try:
            self.session.approve()
            self.log("All ready plans approved. Manual blockers still require a valid choice.")
            self.refresh_jobs()
        except Exception as exc:
            self.error("Could not approve plans", str(exc))

    def approve_selected(self):
        job = self.selected_job()
        if not job:
            return
        try:
            approved = self.session.approve(job["id"])
            self.log(f"Approved plan: {job['source_name']} / {job['target']}" if approved else
                     "No approval changed. Resolve the selected plan's blockers or retry the cancelled output first.")
            self.refresh_jobs()
        except Exception as exc:
            self.error("Could not approve plan", str(exc))

    def apply_choices(self):
        job = self.selected_job()
        if not job:
            return
        changes = dict(job.get("adjustments") or {})
        changes.update(rotation_override=self.rotation.currentData(), caption_offset_ms=self.caption_offset.value(), trim_captions=self.trim_captions.isChecked(), accept_clipped=self.accept_clipped.isChecked(), captions_reviewed=self.captions_reviewed.isChecked())
        reference = self.caption_reference.text().strip()
        if reference:
            changes["caption_reference"] = reference
        self._start_work("Updating selected plan", lambda emit: self.session.update_job(job["id"], changes), lambda result: self.log("Selected plan updated. Review the proposed fixes before approval."))

    def start_queue(self):
        if self.session:
            self._start_work("Exporting queue", lambda emit: self.session.run(on_event=emit), lambda result: self.log("Queue run finished. Completed output files are preserved."))

    def stop_after_current(self):
        if self.session:
            self.session.stop_after_current()
            self.log("Stop requested. The current output finishes safely; pending work stays saved.")
            self.statusBar().showMessage("Stopping after the current file. Pending work will remain resumable.")

    def cancel_selected(self):
        job = self.selected_job()
        if not job:
            return
        try:
            self.session.cancel(job["id"])
            self.log(f"Cancellation requested: {job['source_name']} / {job['target']}")
            if not self._busy:
                self.refresh_jobs()
        except Exception as exc:
            self.error("Could not cancel output", str(exc))

    def retry_selected(self):
        job = self.selected_job()
        if not job:
            return
        try:
            self.session.retry(job["id"])
            self.log(f"Queued for safe retry: {job['source_name']} / {job['target']}")
            self.refresh_jobs()
        except Exception as exc:
            self.error("Could not retry output", str(exc))

    def verify_delivery(self):
        if self.session and hasattr(self.session, "verify_delivery"):
            self._start_work("Checking exported files", lambda emit: self.session.verify_delivery(), self._show_verification)

    def _show_verification(self, result):
        self.output_report.setPlainText(_delivery_text(result))
        self.tabs.setCurrentIndex(2)
        self.log("Fresh output check finished. Review the actual observations in Checked delivery.")

    def package_delivery(self, *, current_outputs_only=False):
        if self.session and hasattr(self.session, "package_zip"):
            self._start_work("Creating checked delivery ZIP",
                lambda emit: self.session.package_zip(current_outputs_only=current_outputs_only),
                lambda path: self._package_created(path, current_outputs_only=current_outputs_only))

    def _package_created(self, path, *, current_outputs_only=False):
        scope = ("Current verified outputs only. Excluded paths are listed in the ZIP manifest. The folder readiness has not changed."
                 if current_outputs_only else "Current verified outputs from a checked delivery folder.")
        self.output_report.setPlainText(f"Delivery ZIP created locally:\n{path}\n\n{scope}\n\n" + _text(self.session.manifest()))
        self.tabs.setCurrentIndex(2)
        self.log(f"Created checked delivery ZIP: {path}")

    def open_selected_source(self):
        job = self.selected_job()
        if job:
            self._open_local(Path(job["source_path"]))

    def open_selected_output(self):
        job = self.selected_job()
        if job and job.get("status") == "complete" and job.get("output"):
            self._open_local(Path(job["output"]))

    def open_output_folder(self):
        if self._project:
            target = self._project / "delivery"
            self._open_local(target if target.exists() else self._project)

    def _open_local(self, path):
        if path.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.resolve())))
        else:
            self.error("Local file unavailable", str(path))

    def show_about(self):
        QMessageBox.about(self, "About Magic Encoder", "Magic Encoder by Magic Hour\nCopyright 2026 Magic Hour.\n\nFree, open-source local batch conversion and checked delivery.\nNo account, telemetry, updater or network service.\n\nGPL-3.0-or-later. You may redistribute and modify this program under GNU GPL version 3 or any later version. This program comes without any warranty.\n\nUses FFmpeg/ffprobe and Qt for Python.\nSee LICENSE, NOTICE.md and licenses/ in the installed package for source and redistribution terms.\n\nAdobe project files and AME preset import are not supported.\nDelivery checks do not certify a platform upload.")

    def log(self, message):
        timestamp = dt.datetime.now().strftime("%H:%M:%S")
        self.activity.appendPlainText(f"{timestamp}  {message}")

    def error(self, title, message):
        self.log(f"{title}: {message}")
        self.statusBar().showMessage(str(message))
        QMessageBox.warning(self, title, message)

    def closeEvent(self, event):
        if self._busy:
            self._closing = True
            if self.session and self._busy == "Exporting queue":
                self.session.stop_after_current()
            elif self.session and self._reinspect_job_id:
                self.session.cancel(self._reinspect_job_id)
            self.statusBar().showMessage("Finishing the current operation safely, then closing. Queue is saved locally.")
            event.ignore()
            return
        self._preview_key = ""
        previous = (self._preview_process, self._fix_preview_process)
        self._preview_process = self._fix_preview_process = None
        for process in previous:
            self._retire_preview(process)
        for process in tuple(self._retiring_preview_processes):
            if process.state() != QProcess.ProcessState.NotRunning:
                process.kill()
                process.waitForFinished(1000)
            self._preview_retired(process)
        if self._retiring_preview_processes:
            self.statusBar().showMessage("Closing local preview processes safely…")
            QTimer.singleShot(50, self.close)
            event.ignore()
            return
        if self.session:
            self.session.close()
        event.accept()


def configure_application() -> QApplication:
    """Shared native startup for the real app and offline install smoke."""
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName("Magic Encoder")
    app.setOrganizationName("Magic Hour")
    app.setStyle("Fusion")
    for location in (Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1])) / "fonts" / "DejaVuSans.ttf", Path(__file__).resolve().parents[1] / "vendor" / "fonts" / "DejaVuSans.ttf"):
        if location.is_file():
            QFontDatabase.addApplicationFont(str(location))
            break
    app.setFont(QFont("DejaVu Sans", 10))
    return app


def run_gui(project_dir: Path | str | None = None, source_folder: Path | str | None = None) -> int:
    app = configure_application()
    window = MainWindow(project_dir=project_dir, source_folder=source_folder)
    window.show()
    return app.exec()
