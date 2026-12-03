"""Exercise the complete native preset contract through actual Qt controls."""
from __future__ import annotations

import dataclasses
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6.QtCore")
from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QMessageBox

from magic_encoder.core import Preset
from magic_encoder.ui import PresetEditor, STYLE, configure_application


def custom_preset(**changes):
    values = dict(id="campaign_mono", name="Mono campaign", width=1080, height=1350,
                  fps="30000/1001", duration_seconds=None, min_duration=1.234567891,
                  max_duration=599.987654321, crf=17, audio_bitrate=192123,
                  sample_rate=32000, channels=1, max_peak_dbfs=-1.2345,
                  fit="crop", require_captions=False, min_bytes=321,
                  max_bytes=99_999_999_999)
    values.update(changes)
    return Preset(**values)


@pytest.fixture
def native_editor():
    app = configure_application()
    app.setQuitOnLastWindowClosed(False)
    dialogs = []

    def create(preset):
        editor = PresetEditor(preset)
        editor.setStyleSheet(STYLE)
        dialogs.append(editor)
        editor.show()
        app.processEvents()
        return editor

    yield app, create
    for editor in dialogs:
        editor.close()
        editor.deleteLater()
    app.processEvents()


def click_save(app, editor):
    QTest.mouseClick(editor.buttons.button(QDialogButtonBox.StandardButton.Save), Qt.MouseButton.LeftButton)
    app.processEvents()


def test_rename_preserves_every_other_contract_value(native_editor):
    app, create = native_editor
    original = custom_preset()
    before = original.to_dict()
    editor = create(original)
    assert editor.bitrate.value() == 192.123
    assert editor.sample_rate.currentData() == 32000
    assert editor.channels.currentData() == 1
    assert not editor.exact_duration.isChecked()
    editor.name.selectAll()
    QTest.keyClicks(editor.name, "Renamed mono campaign")
    click_save(app, editor)
    assert editor.result() == QDialog.DialogCode.Accepted
    assert editor.value == dataclasses.replace(original, name="Renamed mono campaign")
    assert original.to_dict() == before


@pytest.mark.parametrize("duration", [0.0, 1.234567891])
def test_existing_exact_duration_survives_rename(native_editor, duration):
    app, create = native_editor
    original = custom_preset(duration_seconds=duration, min_duration=0, max_peak_dbfs=-1.234567891)
    editor = create(original)
    assert editor.exact_duration.isChecked()
    assert editor.duration.value() == round(duration, 6)
    editor.name.setText("Exact length renamed")
    click_save(app, editor)
    assert editor.value == dataclasses.replace(original, name="Exact length renamed")


def test_edit_contract_fields_and_retain_destination_identity(native_editor):
    app, create = native_editor
    original = custom_preset()
    editor = create(original)
    editor.name.setText("Landscape delivery")
    editor.width.setValue(1920)
    editor.height.setValue(1080)
    editor.fps.setText("24000/1001")
    editor.min_duration.setValue(2.123456)
    editor.max_duration.setValue(15.654321)
    editor.exact_duration.setChecked(True)
    editor.duration.setValue(9.876543)
    editor.crf.setValue(21)
    editor.bitrate.setValue(256.789)
    editor.sample_rate.setCurrentIndex(editor.sample_rate.findData(44100))
    editor.channels.setCurrentIndex(editor.channels.findData(2))
    editor.peak.setValue(-3.456789)
    editor.fit.setCurrentIndex(editor.fit.findData("pad"))
    editor.captions.setChecked(True)
    editor.min_bytes.setText("123456789")
    editor.max_bytes.setText("99999999998")
    click_save(app, editor)
    expected = dataclasses.replace(original, name="Landscape delivery", width=1920, height=1080,
                                   fps="24000/1001", min_duration=2.123456, max_duration=15.654321,
                                   duration_seconds=9.876543, crf=21, audio_bitrate=256789,
                                   sample_rate=44100, channels=2, max_peak_dbfs=-3.456789,
                                   fit="pad", require_captions=True, min_bytes=123456789,
                                   max_bytes=99999999998)
    assert editor.result() == QDialog.DialogCode.Accepted
    assert editor.value == expected
    assert editor.original == original.to_dict()


@pytest.mark.parametrize("invalid", ["duration_bounds", "exact_outside_bounds", "size_bounds", "noninteger_size"])
def test_invalid_contract_keeps_dialog_open_and_original_unchanged(native_editor, invalid):
    app, create = native_editor
    original = custom_preset()
    editor = create(original)
    if invalid == "duration_bounds":
        editor.min_duration.setValue(20)
        editor.max_duration.setValue(10)
    elif invalid == "exact_outside_bounds":
        editor.exact_duration.setChecked(True)
        editor.duration.setValue(0.25)
    elif invalid == "size_bounds":
        editor.min_bytes.setText("1000")
        editor.max_bytes.setText("999")
    else:
        editor.max_bytes.setText("1.5")
    warnings = []
    timer = QTimer()

    def dismiss_actual_warning():
        modal = app.activeModalWidget()
        if isinstance(modal, QMessageBox):
            warnings.append({"title": modal.windowTitle(), "text": modal.text()})
            QTest.mouseClick(modal.button(QMessageBox.StandardButton.Ok), Qt.MouseButton.LeftButton)

    timer.timeout.connect(dismiss_actual_warning)
    timer.start(10)
    try:
        click_save(app, editor)
    finally:
        timer.stop()
    assert warnings and warnings[0]["title"] == "Check preset values"
    assert editor.isVisible()
    assert editor.result() == QDialog.DialogCode.Rejected
    assert editor.value is None
    assert editor.original == original.to_dict()
    assert original == custom_preset()
    # Correct the same controls and use the same Save button, proving a warning
    # leaves a repairable editing state rather than partially accepting changes.
    editor.min_duration.setValue(1)
    editor.max_duration.setValue(600)
    editor.exact_duration.setChecked(False)
    editor.min_bytes.setText("0")
    editor.max_bytes.setText("100000000000")
    click_save(app, editor)
    assert editor.result() == QDialog.DialogCode.Accepted
    assert editor.value.id == original.id


def test_native_scroll_keeps_contract_controls_and_save_reachable(native_editor):
    app, create = native_editor
    editor = create(custom_preset())
    available = editor.screen().availableGeometry()
    # Also exercise the supported minimum desktop size within the real screen.
    editor.resize(600, 640)
    editor.move(available.x() + max(0, (available.width() - editor.size().width()) // 2),
                available.y() + max(0, (available.height() - editor.size().height()) // 2))
    app.processEvents()
    assert available.contains(editor.frameGeometry())
    assert editor.scroll.verticalScrollBar().maximum() > 0
    assert editor.scroll.horizontalScrollBar().maximum() == 0
    observations = {"captured_at": datetime.now(timezone.utc).isoformat(),
                    "platform": app.platformName(), "viewport": [available.width(), available.height()],
                    "dialog_size": [editor.size().width(), editor.size().height()], "reachable": []}
    target = os.environ.get("MAGIC_ENCODER_PRESET_EDITOR_EVIDENCE")
    evidence = Path(target).resolve() if target else None
    if evidence:
        evidence.mkdir(parents=True, exist_ok=True)
        assert editor.grab().save(str(evidence / "01-preset-top.png"))
        if app.platformName() == "xcb":
            assert editor.screen().grabWindow(0).save(str(evidence / "00-desktop-fit.png"))
    for field in (editor.name, editor.min_duration, editor.sample_rate, editor.peak,
                  editor.min_bytes, editor.max_bytes):
        field.setFocus()
        app.processEvents()
        editor.scroll.ensureWidgetVisible(field, 12, 12)
        app.processEvents()
        if field in (editor.min_bytes, editor.max_bytes):
            # QLineEdit's focus rectangle covers its text baseline. Exercise
            # the real scroll-bar End key to expose the whole final control.
            QTest.keyClick(editor.scroll.verticalScrollBar(), Qt.Key.Key_End)
            app.processEvents()
        rect = field.rect()
        rect.moveTopLeft(field.mapTo(editor.scroll.viewport(), rect.topLeft()))
        assert editor.scroll.viewport().rect().contains(rect), (field.accessibleName(), rect,
                   editor.scroll.verticalScrollBar().value(), editor.scroll.verticalScrollBar().maximum())
        assert field.accessibleName()
        observations["reachable"].append(field.accessibleName())
    save = editor.buttons.button(QDialogButtonBox.StandardButton.Save)
    rect = save.rect()
    rect.moveTopLeft(save.mapTo(editor, rect.topLeft()))
    assert editor.rect().contains(rect)
    if evidence:
        assert editor.grab().save(str(evidence / "02-preset-bottom.png"))
        if app.platformName() == "xcb":
            assert editor.screen().grabWindow(0).save(str(evidence / "03-desktop-bottom-fit.png"))
        observations["ui_sha256"] = hashlib.sha256(Path(__file__).resolve().parents[1].joinpath("magic_encoder/ui.py").read_bytes()).hexdigest()
        observations["test_sha256"] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
        observations["screenshots"] = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(evidence.glob("*.png"))}
    click_save(app, editor)
    assert editor.value == custom_preset()
    if evidence:
        observations["saved_contract"] = editor.value.to_dict()
        observations["unchanged_contract_passed"] = True
        (evidence / "receipt.json").write_text(json.dumps(observations, indent=2) + "\n")
