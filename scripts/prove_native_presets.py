"""Actual menu/picker/editor save and fresh-process selection, without UI injection."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import time


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--mode", choices=("save", "reuse"), required=True)
    args = parser.parse_args()
    sys.path.insert(0, str(args.root))
    source_before = {name:hashlib.sha256((args.root / name).read_bytes()).hexdigest() for name in ("magic_encoder/ui.py", "magic_encoder/core.py", "magic_encoder/presets.py")}
    from PySide6.QtCore import QTimer, Qt, QPoint
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QDialogButtonBox, QFileDialog, QInputDialog, QLineEdit
    from magic_encoder.core import canonical
    from magic_encoder.presets import PresetLibrary, load_preset_file
    from magic_encoder.ui import MainWindow, PresetEditor, SavedPresetChooser, configure_application

    QApplication.setAttribute(Qt.ApplicationAttribute.AA_DontUseNativeDialogs, True)
    app = configure_application()
    app.setQuitOnLastWindowClosed(False)
    window = MainWindow()
    window.resize(*( (1060, 700) if args.mode == "save" else (1344, 720)))
    window.show()
    failures, observed_errors, events = [], [], []
    expected_errors = []
    started = time.monotonic()
    snapshots = {}
    workspace = args.workspace
    workspace.mkdir(parents=True, exist_ok=True)
    expected = load_preset_file(workspace / "authored.magic-preset.json")
    library = PresetLibrary()

    def note(action, **detail):
        events.append({"elapsed_seconds": round(time.monotonic() - started, 6), "action": action, **detail})

    def screenshot(name):
        target = workspace / (args.mode + "-" + name + ".png")
        image = window.screen().grabWindow(0) if app.platformName() == "xcb" else window.grab()
        assert image.save(str(target))
        note("Actual native screenshot", path=str(target))

    def fail(message):
        failures.append(str(message))
        modal = app.activeModalWidget()
        if modal is not None:
            modal.reject()

    def protected(call):
        def wrapped():
            try: call()
            except BaseException as exc: fail(type(exc).__name__ + ": " + str(exc))
        return wrapped

    def errors(title, message):
        detail = title + ": " + str(message)
        observed_errors.append(detail)
        if expected_errors:
            assert expected_errors.pop(0) in detail, detail
        else:
            fail(detail)

    window.error = errors

    def click(widget):
        QTest.mouseClick(widget, Qt.MouseButton.LeftButton)
        app.processEvents()

    def enter(widget, text):
        widget.setFocus()
        QTest.keyClick(widget, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
        app.clipboard().setText(text)
        QTest.keyClick(widget, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
        app.processEvents()
        assert widget.text() == text

    def wait_idle():
        deadline = time.monotonic() + 90
        while window._busy and time.monotonic() < deadline:
            app.processEvents()
            QTest.qWait(20)
        app.processEvents()
        assert not window._busy, "Worker exceeded ninety seconds"
        assert not failures, failures

    def menu(index, action_name, modal=None):
        button = window.preset_edits[index]
        action = next(action for action in button.menu().actions() if action.objectName() == action_name + str(index))
        def choose_action():
            assert button.menu().isVisible(), "Actual preset menu did not open"
            screenshot("menu-" + action_name)
            if modal is not None:
                QTimer.singleShot(150, protected(modal))
            QTest.mouseClick(button.menu(), Qt.MouseButton.LeftButton,
                             pos=button.menu().actionGeometry(action).center())
        QTimer.singleShot(100, protected(choose_action))
        QTest.mouseClick(button, Qt.MouseButton.LeftButton,
                         pos=QPoint(button.width() - 7, button.height() // 2))
        app.processEvents()
        assert not failures, failures
        note("Clicked actual card menu action", action_name=action_name, index=index)

    def fill_file():
        modal = app.activeModalWidget()
        assert isinstance(modal, QFileDialog), type(modal)
        edit = modal.findChild(QLineEdit, "fileNameEdit")
        assert edit is not None
        enter(edit, str(workspace / "authored.magic-preset.json"))
        buttons = modal.findChild(QDialogButtonBox)
        click(buttons.button(QDialogButtonBox.StandardButton.Open))

    def save_name():
        modal = app.activeModalWidget()
        assert isinstance(modal, QInputDialog), type(modal)
        edit = modal.findChild(QLineEdit)
        enter(edit, "Campaign Café Ω")
        screenshot("save-name")
        buttons = modal.findChild(QDialogButtonBox)
        click(buttons.button(QDialogButtonBox.StandardButton.Ok))

    def choose_saved():
        modal = app.activeModalWidget()
        assert isinstance(modal, SavedPresetChooser), type(modal)
        item = next(modal.entries.item(i) for i in range(modal.entries.count()) if modal.entries.item(i).text() == "Campaign Café Ω")
        QTest.mouseClick(modal.entries.viewport(), Qt.MouseButton.LeftButton,
                         pos=modal.entries.visualItemRect(item).center())
        screenshot("saved-chooser")
        click(modal.buttons.button(QDialogButtonBox.StandardButton.Open))

    def run():
        try:
            screenshot("initial")
            if args.mode == "save":
                # A genuine inspected and approved queue exists before any
                # library action. Its entire frozen payload must stay intact.
                enter(window.project_path, str(workspace / "prior project"))
                enter(window.source_path, str(workspace / "source"))
                QTest.keyClick(window.source_path, Qt.Key.Key_Return)
                wait_idle()
                click(window.approve_button)
                frozen = canonical(window._jobs)
                assert len(window._jobs) == 2 and all(job["approved"] for job in window._jobs)
                assert not library.directory.exists(), "Startup or ordinary inspection created a preset library"
                menu(0, "loadPresetFile", fill_file)
                assert window.presets[0] == expected
                assert canonical(window._jobs) == frozen
                assert not library.directory.exists(), "Explicit preset-file loading created a library"
                def rename_editor():
                    modal = app.activeModalWidget()
                    assert isinstance(modal, PresetEditor), type(modal)
                    enter(modal.name, "Renamed authored Ω")
                    click(modal.buttons.button(QDialogButtonBox.StandardButton.Save))
                QTimer.singleShot(100, protected(rename_editor))
                click(window.preset_edits[0])
                assert window.presets[0].name == "Renamed authored Ω"
                before = window.presets[0].to_dict()
                menu(0, "savePreset", save_name)
                saved = window.presets[0]
                assert saved.name == "Campaign Café Ω" and saved.id.startswith("preset-")
                assert {k:v for k,v in saved.to_dict().items() if k not in ("id","name")} == {k:v for k,v in before.items() if k not in ("id","name")}
                assert library.get(saved.id) == saved
                assert canonical(window._jobs) == frozen
                expected_errors.append("other output already uses")
                prior_second = window.presets[1]
                menu(1, "useSavedPreset", choose_saved)
                assert not expected_errors and window.presets[1] == prior_second
                assert canonical(window._jobs) == frozen
                snapshots.update(saved=saved.to_dict(), queued_payload_unchanged=True,
                                 original_queued_presets=[job["preset"] for job in window._jobs])
                (workspace / "saved.json").write_text(json.dumps(saved.to_dict(), ensure_ascii=False, indent=2)+"\n")
                screenshot("saved-card")
                note("Saved all seventeen fields through the actual menu and preserved the approved queue")
            else:
                menu(0, "useSavedPreset", choose_saved)
                saved = json.loads((workspace / "saved.json").read_text())
                assert window.presets[0].to_dict() == saved
                click(window.preset_checks[1])
                enter(window.project_path, str(workspace / "fresh project"))
                enter(window.source_path, str(workspace / "source"))
                QTest.keyClick(window.source_path, Qt.Key.Key_Return)
                wait_idle()
                assert len(window._jobs) == 1 and window._jobs[0]["preset"] == saved
                click(window.approve_button)
                click(window.start_button)
                wait_idle()
                assert window._jobs[0]["status"] == "complete", window._jobs[0].get("error")
                click(window.verify_button)
                wait_idle()
                verification = window.session.verify_delivery()
                assert verification["ok"], verification
                snapshots.update(saved=saved, final_job=window._jobs[0], fresh_verification=verification)
                screenshot("exported-and-checked")
                note("Fresh process selected the actual saved name, exported real media and passed fresh checks")
            window._busy = "Testing disabled preset controls"
            window._controls()
            assert all(not action.isEnabled() for action in window.preset_actions)
            window._busy = ""
            window._controls()
            assert all(action.isEnabled() for action in window.preset_actions)
        except BaseException as exc:
            fail(type(exc).__name__ + ": " + str(exc))
        finally:
            if not window._busy:
                window.close()
            app.quit()

    QTimer.singleShot(250, run)
    app.exec()
    source_after = {name:hashlib.sha256((args.root / name).read_bytes()).hexdigest() for name in source_before}
    if source_before != source_after:
        failures.append("Source inputs changed during the native proof; rerun against settled source")
    receipt = {"pid": os.getpid(), "mode": args.mode, "platform": app.platformName(),
               "viewport": [window.width(), window.height()], "failures": failures,
               "events": events, "expected_error_observations": observed_errors,
               "snapshots": snapshots,
               "source_hashes": source_before, "source_inputs_unchanged": source_before == source_after}
    (workspace / (args.mode + "-receipt.json")).write_text(json.dumps(receipt, ensure_ascii=False, indent=2)+"\n")
    print(json.dumps({"ok": not failures, "mode":args.mode,"pid":os.getpid(),"failures":failures}))
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
