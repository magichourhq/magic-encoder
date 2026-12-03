"""Real file/process regression checks for named local delivery contracts."""
from __future__ import annotations

import dataclasses
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

import pytest

pytestmark = pytest.mark.skipif(int(os.environ.get("MAGIC_ENCODER_TEST_PHASE", "3")) < 3,
                                reason="Named local presets, hours 8–12")

from magic_encoder.core import EncoderError, Preset
from magic_encoder.presets import (LOCK_CONTENT, MAX_BYTES, SUFFIX, PresetLibrary,
    decode_preset_document, default_preset_directory, encode_preset_document,
    export_preset_file, load_preset_batch, load_preset_file)


def custom(**changes):
    values = dict(id="original", name="Campaign Ω", width=180, height=320,
                  fps="30000/1001", duration_seconds=None, min_duration=1.234567891,
                  max_duration=599.987654321, crf=17, audio_bitrate=192123,
                  sample_rate=32000, channels=1, max_peak_dbfs=-3.234567891,
                  fit="crop", require_captions=False, min_bytes=321,
                  max_bytes=99_999_999_999)
    values.update(changes)
    return Preset(**values)


def test_full_contract_copy_and_fresh_process_round_trip(tmp_path):
    library = PresetLibrary(tmp_path / "library")
    original = custom()
    saved = library.save_copy(original, "Named campaign Ω")
    assert saved.id.startswith("preset-") and len(saved.id) == 39
    assert dataclasses.replace(saved, id=original.id, name=original.name) == original
    script = "from magic_encoder.presets import PresetLibrary; import json,sys; print(json.dumps(PresetLibrary(__import__('pathlib').Path(sys.argv[1])).get(sys.argv[2]).to_dict()))"
    result = subprocess.run([sys.executable, "-c", script, str(library.directory), saved.id],
                            cwd=tmp_path, env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1])},
                            capture_output=True, text=True, timeout=20, check=True)
    assert json.loads(result.stdout) == saved.to_dict()
    renamed = library.save_copy(saved, "Second name")
    assert dataclasses.replace(renamed, id=saved.id, name=saved.name) == saved
    assert len(library.list()) == 2
    assert (library.directory.stat().st_mode & 0o777) == 0o700


@pytest.mark.parametrize("change", ["unknown", "missing", "version_bool", "version_future", "format", "nested_duplicate", "top_duplicate", "nonfinite", "utf8", "oversized", "name_space", "name_control", "unsafe_id", "id_type", "bool_number"])
def test_invalid_documents_are_rejected(change):
    data = json.loads(encode_preset_document(custom()))
    if change == "unknown": data["unknown"] = 1
    elif change == "missing": del data["preset"]["max_peak_dbfs"]
    elif change == "version_bool": data["schema_version"] = True
    elif change == "version_future": data["schema_version"] = 2
    elif change == "format": data["format"] = "adobe-epr"
    elif change == "name_space": data["preset"]["name"] = " Campaign"
    elif change == "name_control": data["preset"]["name"] = "Campaign\nname"
    elif change == "unsafe_id": data["preset"]["id"] = "../elsewhere"
    elif change == "id_type": data["preset"]["id"] = []
    elif change == "bool_number": data["preset"]["width"] = True
    raw = json.dumps(data).encode()
    if change == "nested_duplicate": raw = raw.replace(b'"width": 180', b'"width": 180, "width": 720')
    elif change == "top_duplicate": raw = b'{"format":"magic-encoder-preset",' + raw[1:]
    elif change == "nonfinite": raw = raw.replace(b'"max_peak_dbfs": -3.234567891', b'"max_peak_dbfs": NaN')
    elif change == "utf8": raw = b"\xff"
    elif change == "oversized": raw = b" " * (MAX_BYTES + 1)
    with pytest.raises(EncoderError): decode_preset_document(raw)


def test_unicode_duplicates_ids_corruption_and_filename_are_preserved(tmp_path):
    library = PresetLibrary(tmp_path / "library")
    first = library.save_copy(custom(), "Café")
    path = library.directory / (first.id + SUFFIX)
    before = (path.read_bytes(), path.stat().st_mtime_ns)
    for name in ("CAFÉ", "Cafe\u0301"):
        with pytest.raises(EncoderError, match="name is already"):
            library.save_copy(custom(), name)
    exchange = tmp_path / ("exchange" + SUFFIX)
    export_preset_file(exchange, first)
    with pytest.raises(EncoderError, match="ID is already"):
        library.import_file(exchange)
    bad = library.directory / ("wrong-name" + SUFFIX)
    export_preset_file(bad, custom())
    with pytest.raises(EncoderError, match="file name"):
        library.list()
    assert (path.read_bytes(), path.stat().st_mtime_ns) == before
    bad.write_bytes(b"not JSON")
    with pytest.raises(EncoderError): library.save_copy(custom(), "Third")
    assert (path.read_bytes(), path.stat().st_mtime_ns) == before


def test_no_startup_writes_and_absolute_location_rules(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("MAGIC_ENCODER_PRESET_DIR", raising=False)
    monkeypatch.setenv("XDG_DATA_HOME", "relative")
    assert default_preset_directory() == home / ".local/share/magic-encoder/presets"
    library = PresetLibrary()
    assert library.list() == [] and not home.exists()
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    assert default_preset_directory() == tmp_path / "xdg/magic-encoder/presets"
    monkeypatch.setenv("MAGIC_ENCODER_PRESET_DIR", str(tmp_path / "explicit"))
    assert default_preset_directory() == tmp_path / "explicit"
    for invalid in ("relative", ""):
        monkeypatch.setenv("MAGIC_ENCODER_PRESET_DIR", invalid)
        with pytest.raises(EncoderError, match="absolute"): PresetLibrary()
    with pytest.raises(EncoderError, match="absolute"): PresetLibrary(Path("relative"))


def test_existing_files_links_lock_and_special_input_are_preserved(tmp_path):
    target = tmp_path / "original"
    target.write_bytes(b"user original")
    before = (target.read_bytes(), target.stat().st_mtime_ns)
    with pytest.raises(EncoderError, match="already exists"):
        export_preset_file(target, custom())
    link = tmp_path / "link"
    link.symlink_to(target)
    with pytest.raises(EncoderError): load_preset_file(link)
    with pytest.raises(EncoderError, match="already exists"):
        export_preset_file(link, custom())
    directory = tmp_path / "real"
    directory.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(directory, target_is_directory=True)
    with pytest.raises(EncoderError): PresetLibrary(alias / "library").save_copy(custom(), "New")
    assert not list(directory.iterdir())
    library = PresetLibrary(tmp_path / "library")
    library.directory.mkdir()
    lock = library.directory / ".magic-encoder-preset-lock"
    lock.write_bytes(b"unrelated lock bytes")
    lock_before = (lock.read_bytes(), lock.stat().st_mtime_ns)
    with pytest.raises(EncoderError, match="unrelated"): library.save_copy(custom(), "New")
    assert lock_before == (lock.read_bytes(), lock.stat().st_mtime_ns)
    fifo = tmp_path / "fifo"
    os.mkfifo(fifo)
    with pytest.raises(EncoderError, match="regular"): load_preset_file(fifo)
    assert link.is_symlink() and before == (target.read_bytes(), target.stat().st_mtime_ns)


@pytest.mark.parametrize("boundary", ["after_link", "link_failure"])
def test_replaced_publication_stage_is_retained_without_unlink(tmp_path, monkeypatch, boundary):
    import errno
    import magic_encoder.presets as module
    target=tmp_path/("export"+SUFFIX)
    foreign=tmp_path/'authored foreign file'
    foreign.write_bytes(b'Foreign authored entry at the exact finally boundary')
    authored=(foreign.stat().st_ino,foreign.read_bytes(),foreign.stat().st_mtime_ns)
    real_link=module.os.link
    def replace_exact_stage(source,destination,**kwargs):
        if Path(destination)==target:
            if boundary=='after_link':real_link(source,destination,**kwargs)
            os.replace(foreign,source)
            if boundary=='link_failure':raise OSError(errno.EIO,'Injected actual link failure')
            return
        return real_link(source,destination,**kwargs)
    monkeypatch.setattr(module.os,'link',replace_exact_stage)
    if boundary=='link_failure':
        with pytest.raises(EncoderError,match='atomically'):export_preset_file(target,custom())
        assert not target.exists()
    else:
        export_preset_file(target,custom())
        assert load_preset_file(target)==custom()
    history=tmp_path/'.magic-encoder-preset-history'
    retained=list(history.iterdir())
    assert len(retained)==1
    saved=retained[0]
    assert (saved.stat().st_ino,saved.read_bytes(),saved.stat().st_mtime_ns)==authored
    assert not list(tmp_path.glob('.magic-preset-stage-*'))


def test_ordinary_publication_retains_hardlink_and_rejects_foreign_history_link(tmp_path):
    target=tmp_path/('ordinary'+SUFFIX)
    export_preset_file(target,custom())
    history=tmp_path/'.magic-encoder-preset-history'
    retained=list(history.iterdir())
    assert len(retained)==1 and retained[0].stat().st_ino==target.stat().st_ino
    assert retained[0].read_bytes()==encode_preset_document(custom())
    assert (history.stat().st_mode & 0o777)==0o700
    other=tmp_path/'other';other.mkdir()
    outside=tmp_path/'foreign history';outside.mkdir();(outside/'authored').write_bytes(b'preserve')
    (other/'.magic-encoder-preset-history').symlink_to(outside,target_is_directory=True)
    with pytest.raises(EncoderError,match='symbolic link'):
        export_preset_file(other/('must not exist'+SUFFIX),custom())
    assert list(path.name for path in outside.iterdir())==['authored']
    assert not list(other.glob('.magic-preset-stage-*'))


def test_busy_lock_returns_promptly_without_mutating_entries(tmp_path):
    import fcntl
    library = PresetLibrary(tmp_path / "library")
    first = library.save_copy(custom(), "First")
    lock = library.directory / ".magic-encoder-preset-lock"
    with lock.open("r+b") as stream:
        fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        started = time.monotonic()
        with pytest.raises(EncoderError, match="busy"): library.save_copy(custom(), "Second")
        assert time.monotonic() - started < 1
    assert library.list() == [first]


def test_atomic_crash_and_concurrent_processes_preserve_prior_entry(tmp_path):
    library = PresetLibrary(tmp_path / "library")
    first = library.save_copy(custom(), "First")
    first_path = library.directory / (first.id + SUFFIX)
    first_before = (first_path.read_bytes(), first_path.stat().st_mtime_ns)
    marker = tmp_path / "barrier"
    script = """import os,sys,time
from pathlib import Path
from magic_encoder.core import Preset
import magic_encoder.presets as p
real=p.os.link
def stop_before_entry(source,target,**kwargs):
    if str(target).endswith(p.SUFFIX):
        Path(sys.argv[2]).write_text(str(source))
        while True: time.sleep(.02)
    return real(source,target,**kwargs)
p.os.link=stop_before_entry
p.PresetLibrary(Path(sys.argv[1])).save_copy(Preset(),'Interrupted')
"""
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1])}
    child = subprocess.Popen([sys.executable, "-c", script, str(library.directory), str(marker)],
                             cwd=tmp_path, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        deadline = time.monotonic() + 10
        while not marker.exists() and child.poll() is None and time.monotonic() < deadline:
            time.sleep(.02)
        assert marker.exists(), child.communicate(timeout=1)
        os.kill(child.pid, signal.SIGKILL)
        child.communicate(timeout=5)
        assert child.returncode == -signal.SIGKILL
    finally:
        if child.poll() is None: child.kill(); child.communicate(timeout=5)
    assert library.list() == [first]
    script = "from magic_encoder.presets import PresetLibrary; from magic_encoder.core import Preset; from pathlib import Path; import sys; PresetLibrary(Path(sys.argv[1])).save_copy(Preset(),'Concurrent')"
    children = [subprocess.Popen([sys.executable, "-c", script, str(library.directory)],
                cwd=tmp_path, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE) for _ in range(2)]
    answers = [child.communicate(timeout=10) for child in children]
    assert sorted(child.returncode for child in children) == [0, 1], answers
    assert len(library.list()) == 2
    assert first_before == (first_path.read_bytes(), first_path.stat().st_mtime_ns)
    assert Path(marker.read_text()).is_file(), "Do not remove an uncertain orphan stage"


def test_strict_legacy_batch_compatibility(tmp_path):
    path = tmp_path / "raw.json"
    path.write_text('{"id":"legacy","width":180,"height":320}', encoding="utf-8")
    assert load_preset_batch(path)[0].id == "legacy"
    export_preset_file(tmp_path / ("portable" + SUFFIX), custom())
    assert load_preset_batch(tmp_path / ("portable" + SUFFIX)) == [custom()]
    for raw in ('{"id":"one","id":"two"}', '[]', '[{},{}]', '[NaN]'):
        path.write_text(raw, encoding="utf-8")
        with pytest.raises(EncoderError): load_preset_batch(path)


def test_unreadable_library_and_readonly_destination_are_not_relocated(tmp_path):
    library = PresetLibrary(tmp_path / "library")
    saved = library.save_copy(custom(), "Original")
    path = library.directory / (saved.id + SUFFIX)
    before = (path.read_bytes(), path.stat().st_mtime_ns)
    library.directory.chmod(0o100)
    try:
        with pytest.raises((EncoderError, OSError)): library.list()
    finally:
        library.directory.chmod(0o500)
    try:
        with pytest.raises((EncoderError, OSError)): library.save_copy(custom(), "Cannot write")
    finally:
        library.directory.chmod(0o700)
    assert before == (path.read_bytes(), path.stat().st_mtime_ns)
    assert library.list() == [saved]


def test_first_lock_initialization_crash_has_no_partial_lock(tmp_path):
    library = PresetLibrary(tmp_path / "library")
    library.directory.mkdir()
    prior = custom()
    prior_path = library.directory / (prior.id + SUFFIX)
    export_preset_file(prior_path, prior)
    before = prior_path.read_bytes(), prior_path.stat().st_mtime_ns
    marker = tmp_path / "lock-barrier"
    script = """import sys,time
from pathlib import Path
from magic_encoder.core import Preset
import magic_encoder.presets as p
real=p.os.link
def stop_before_lock(source,target,**kwargs):
    if Path(target).name == '.magic-encoder-preset-lock':
        Path(sys.argv[2]).write_text(str(source))
        while True: time.sleep(.02)
    return real(source,target,**kwargs)
p.os.link=stop_before_lock
p.PresetLibrary(Path(sys.argv[1])).save_copy(Preset(),'New')
"""
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1])}
    child = subprocess.Popen([sys.executable, "-c", script, str(library.directory), str(marker)],
                             cwd=tmp_path, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        deadline = time.monotonic() + 10
        while not marker.exists() and child.poll() is None and time.monotonic() < deadline:
            time.sleep(.02)
        assert marker.exists(), child.communicate(timeout=1)
        child.kill(); child.communicate(timeout=5)
        assert child.returncode == -signal.SIGKILL
    finally:
        if child.poll() is None: child.kill(); child.communicate(timeout=5)
    assert not (library.directory / ".magic-encoder-preset-lock").exists()
    assert library.list() == [prior]
    library.save_copy(custom(), "Fresh process retry")
    assert len(library.list()) == 2
    assert before == (prior_path.read_bytes(), prior_path.stat().st_mtime_ns)
