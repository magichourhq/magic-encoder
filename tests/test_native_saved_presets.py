"""Two complete native processes exercise real menus and a saved contract export."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

pytest.importorskip("PySide6.QtWidgets")
pytestmark = pytest.mark.skipif(int(os.environ.get("MAGIC_ENCODER_TEST_PHASE", "3")) < 3,
                                reason="Named local presets, hours 8–12")

from magic_encoder.core import Preset
from magic_encoder.presets import export_preset_file

ROOT = Path(__file__).resolve().parents[1]


def test_fresh_native_process_reuses_all_fields_and_preserves_prior_queue(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    for suffix in (".mp4", ".srt"):
        shutil.copy2(ROOT / "fixtures/campaign" / ("06_unchanged" + suffix), source / ("06_unchanged" + suffix))
    before = {path.name:(hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns) for path in source.iterdir()}
    authored = Preset(id="authored-campaign", name="Authored campaign Ω", width=180, height=320,
                      fps=25, duration_seconds=4, min_duration=1.234567891,
                      max_duration=599.987654321, crf=17, audio_bitrate=192123,
                      sample_rate=32000, channels=1, max_peak_dbfs=-3.234567891,
                      fit="crop", require_captions=True, min_bytes=321, max_bytes=99999999999)
    export_preset_file(tmp_path / "authored.magic-preset.json", authored)
    env = {**os.environ, "QT_QPA_PLATFORM":"offscreen", "PYTHONDONTWRITEBYTECODE":"1",
           "MAGIC_ENCODER_PRESET_DIR":str(tmp_path / "user-library")}
    receipts = []
    for mode in ("save", "reuse"):
        result = subprocess.run([sys.executable, str(ROOT / "scripts/prove_native_presets.py"),
                                 "--root", str(ROOT), "--workspace", str(tmp_path), "--mode", mode],
                                cwd=tmp_path, env=env, capture_output=True, text=True, timeout=180)
        assert result.returncode == 0, result.stdout + result.stderr
        receipt = json.loads((tmp_path / (mode + "-receipt.json")).read_text())
        assert receipt["failures"] == [] and receipt["source_inputs_unchanged"]
        receipts.append(receipt)
    assert receipts[0]["pid"] != receipts[1]["pid"]
    assert receipts[0]["snapshots"]["queued_payload_unchanged"]
    assert receipts[0]["snapshots"]["saved"] == receipts[1]["snapshots"]["final_job"]["preset"]
    assert receipts[1]["snapshots"]["fresh_verification"]["ok"]
    after = {path.name:(hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns) for path in source.iterdir()}
    assert before == after
