"""Exercise the real native queue and worker-thread handoff with local media."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import shutil
import tempfile
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from magic_encoder.ui import MainWindow
    QT_AVAILABLE = True
except ImportError:
    QT_AVAILABLE = False

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(QT_AVAILABLE, "Install the optional native UI dependency to run this integration test")
class NativeQueueIntegrationTests(unittest.TestCase):
    def test_real_import_approval_and_export_through_native_controls(self):
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            self.skipTest("Real local FFmpeg and ffprobe are required")
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(prefix="magic-encoder-ui-") as temporary:
            base = Path(temporary)
            source = base / "Source files"
            source.mkdir()
            original = ROOT / "fixtures" / "campaign" / "06_unchanged.mp4"
            original_caption = original.with_suffix(".srt")
            shutil.copyfile(original, source / original.name)
            shutil.copyfile(original_caption, source / original_caption.name)
            fingerprint = hashlib.sha256(original.read_bytes()).hexdigest()
            window = MainWindow()
            failures = []
            # Suppress only the modal error presentation so a failed worker is
            # reported by the test instead of waiting forever for a dialog.
            window.error = lambda title, message: failures.append(f"{title}: {message}")
            window.show()

            def wait_for_idle(timeout=90):
                deadline = time.monotonic() + timeout
                while window._busy and time.monotonic() < deadline:
                    app.processEvents()
                    QTest.qWait(20)
                app.processEvents()
                self.assertFalse(window._busy, "The native worker did not return control to the queue")
                self.assertFalse(failures, "\n".join(failures))

            try:
                QTest.mouseClick(window.preset_checks[1], Qt.MouseButton.LeftButton)
                window.project_path.setFocus()
                QTest.keyClicks(window.project_path, str(base / "Delivery project"))
                window.source_path.setFocus()
                QTest.keyClicks(window.source_path, str(source))
                QTest.keyClick(window.source_path, Qt.Key.Key_Return)
                wait_for_idle()
                self.assertEqual(window.table.rowCount(), 1)
                self.assertEqual(window._jobs[0]["status"], "pending")
                self.assertFalse(window.start_button.isEnabled(), "Unapproved plans should not enable Start")
                self.assertIn("semantic sync", window.plan.toPlainText().lower())

                QTest.mouseClick(window.approve_button, Qt.MouseButton.LeftButton)
                app.processEvents()
                self.assertTrue(window._jobs[0]["approved"])
                self.assertTrue(window.start_button.isEnabled())
                QTest.mouseClick(window.start_button, Qt.MouseButton.LeftButton)
                wait_for_idle()
                self.assertEqual(window._jobs[0]["status"], "complete")
                output = Path(window._jobs[0]["output"])
                self.assertTrue(output.is_file())
                self.assertEqual(hashlib.sha256(output.read_bytes()).hexdigest(), fingerprint)
                self.assertEqual(hashlib.sha256((source / original.name).read_bytes()).hexdigest(), fingerprint)
                self.assertTrue(output.with_suffix(".srt").is_file())
                self.assertEqual(window.overall.value(), 1000)
                self.assertTrue(window.package_button.isEnabled())
            finally:
                if window._busy and window.session:
                    window.session.stop_after_current()
                    wait_for_idle()
                window.close()
                app.processEvents()


if __name__ == "__main__":
    unittest.main()
