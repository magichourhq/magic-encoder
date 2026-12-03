#!/usr/bin/env python3
"""Check the campaign against an explicitly selected local media-tool stack."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from magic_encoder.core import EncoderSession, LocalTools, default_presets
from scripts.benchmark_queue_scaling import independent_check, owned_media_processes


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def snapshot():
    return {p.name: {"sha256": digest(p), "mtime_ns": p.stat().st_mtime_ns}
            for p in sorted((ROOT / "fixtures/campaign").iterdir()) if p.suffix in (".mp4", ".srt")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ffmpeg", default="/usr/bin/ffmpeg")
    parser.add_argument("--ffprobe", default="/usr/bin/ffprobe")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    work = Path(tempfile.mkdtemp(prefix="magic-encoder-local-stack-"))
    before = snapshot()
    candidate = LocalTools(ffmpeg=args.ffmpeg, ffprobe=args.ffprobe)
    independent = LocalTools(ffmpeg=str(ROOT / "vendor/bin/ffmpeg"), ffprobe=str(ROOT / "vendor/bin/ffprobe"))
    receipt = {"started_at": datetime.now(timezone.utc).isoformat(), "status": "running",
               "core_sha256": digest(ROOT / "magic_encoder/core.py"), "driver_sha256": digest(Path(__file__)),
               "candidate_tools": candidate.versions(), "independent_tools": independent.versions(),
               "source_snapshot": before, "scope": "Six original synthetic campaign clips, both pinned destinations"}
    started = time.monotonic()
    try:
        with EncoderSession(work / "project", tools=candidate) as session:
            session.import_folder(ROOT / "fixtures/campaign", default_presets(),
                                  json.loads((ROOT / "fixtures/approved-adjustments.json").read_text()))
            session.approve()
            session.run()
            jobs = session.jobs()
            assert len(jobs) == 12
            assert all(j["status"] == "complete" for j in jobs), [(j["source_name"], j.get("error")) for j in jobs]
            fresh = session.verify_delivery()
            assert fresh["ok"], fresh
            receipt["outputs"] = [independent_check(independent.tool("ffmpeg"), independent.tool("ffprobe"), j) for j in jobs]
            receipt["fresh_app_checks_passed"] = len(fresh["results"])
        assert snapshot() == before, "An original media file or caption changed"
        assert not owned_media_processes(work), "A task-owned media process still uses this test workspace"
        receipt.update(status="passed", originals_preserved=True, independent_checks_passed=len(receipt["outputs"]))
        shutil.rmtree(work)
        receipt["temporary_workspace_removed"] = True
    except Exception as exc:
        receipt.update(status="failed", error=repr(exc), retained_workspace=str(work))
    receipt.update(finished_at=datetime.now(timezone.utc).isoformat(), elapsed_seconds=time.monotonic() - started)
    (args.output / "receipt.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(json.dumps({k: receipt[k] for k in ("status", "elapsed_seconds")}))
    return 0 if receipt["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
