"""CLI preset persistence and validation before destination-project mutation."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

pytestmark = pytest.mark.skipif(int(os.environ.get("MAGIC_ENCODER_TEST_PHASE", "3")) < 3,
                                reason="Named local presets, hours 8–12")

ROOT = Path(__file__).resolve().parents[1]


def call(tmp_path, *arguments, expected=0, env=None):
    result = subprocess.run([sys.executable, "-m", "magic_encoder", *map(str, arguments)],
                            cwd=tmp_path, capture_output=True, text=True, timeout=30,
                            env={**os.environ, "PYTHONPATH": str(ROOT), "PATH": "",
                                 "MAGIC_ENCODER_PRESET_DIR": str(tmp_path / "library"), **(env or {})})
    assert result.returncode == expected, result.stdout + result.stderr
    assert result.stderr == "", result.stderr
    return json.loads(result.stdout)


def test_save_list_export_import_and_explicit_builtin_export_without_tools(tmp_path):
    listed = call(tmp_path, "preset", "list")
    assert listed["presets"] == [] and not (tmp_path / "library").exists()
    saved = call(tmp_path, "preset", "save", "--builtin", "reels", "--name", "Campaign Café")["preset"]
    assert saved["id"].startswith("preset-") and len(saved) == 17
    assert call(tmp_path, "preset", "list")["presets"] == [saved]
    exported = tmp_path / "exchange.magic-preset.json"
    call(tmp_path, "preset", "export", saved["id"], "--output", exported)
    first = exported.read_bytes(), exported.stat().st_mtime_ns
    assert call(tmp_path, "preset", "export", saved["id"], "--output", exported, expected=2)["ok"] is False
    assert first == (exported.read_bytes(), exported.stat().st_mtime_ns)
    imported = call(tmp_path, "preset", "import", exported, "--directory", tmp_path / "second library")
    assert imported["preset"] == saved
    assert call(tmp_path, "preset", "import", exported, expected=2)["ok"] is False
    call(tmp_path, "preset", "export", "linkedin", "--builtin", "--output", tmp_path / "builtin.json")


@pytest.mark.parametrize("case", ["duplicate_builtin", "duplicate_saved", "unknown_saved", "over_limit", "file_and_saved", "repeated_json_key", "future_format"])
def test_invalid_batch_is_rejected_before_project_creation(tmp_path, case):
    source = tmp_path / "source"
    source.mkdir()
    project = tmp_path / "must not exist"
    saved = call(tmp_path, "preset", "save", "--builtin", "reels", "--name", "Campaign")["preset"]
    arguments = ["export", "--source", source, "--project", project]
    if case == "duplicate_builtin": arguments += ["--preset", "reels", "--preset", "reels"]
    elif case == "duplicate_saved": arguments += ["--saved-preset", saved["id"], "--saved-preset", saved["id"]]
    elif case == "unknown_saved": arguments += ["--saved-preset", "unknown"]
    elif case == "over_limit": arguments += [value for _ in range(17) for value in ("--saved-preset", saved["id"])]
    else:
        path = tmp_path / "settings.json"
        if case == "file_and_saved":
            path.write_text(json.dumps(saved))
            arguments += ["--saved-preset", saved["id"]]
        elif case == "repeated_json_key": path.write_text('{"id":"first","id":"second"}')
        else: path.write_text(json.dumps({"format":"magic-encoder-preset","schema_version":2,"preset":saved}))
        arguments += ["--preset-file", path]
    result = call(tmp_path, *arguments, expected=2)
    assert not result["ok"] and not project.exists()


def test_unwritable_library_does_not_block_explicit_preset_file(tmp_path):
    readonly = tmp_path / "readonly"
    readonly.mkdir()
    readonly.chmod(0o500)
    try:
        env = {"MAGIC_ENCODER_PRESET_DIR":str(readonly / "no-library")}
        output = tmp_path / "builtin.magic-preset.json"
        call(tmp_path, "preset", "export", "reels", "--builtin", "--output", output, env=env)
        assert output.is_file() and not list(readonly.iterdir())
        failed = call(tmp_path, "preset", "save", "--builtin", "reels", "--name", "Needs library", expected=2, env=env)
        assert not failed["ok"] and not list(readonly.iterdir())
    finally:
        readonly.chmod(0o700)
