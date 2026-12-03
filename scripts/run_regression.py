#!/usr/bin/env python3
"""Run real regression tests and bind their result to exact local inputs."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]


def utc():
    return datetime.now(timezone.utc).isoformat()


def inputs():
    paths = set()
    for folder in ("magic_encoder", "scripts", "tests"):
        paths.update((ROOT / folder).rglob("*.py"))
    paths.update((ROOT / "scripts").rglob("*.c"))
    paths.update(ROOT / "vendor/bin" / name for name in
                 ("ffmpeg", "ffprobe", "magic-encoder-owned-tool", "magic-encoder-owned-tool.build.json"))
    paths.update((ROOT / "fixtures").rglob("*"))
    paths.update(ROOT / name for name in ("pyproject.toml", "requirements.txt", "requirements-dev.txt", "scripts/magic_encoder.spec"))
    return {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(paths) if p.is_file() and "__pycache__" not in p.parts}


def tool_inputs():
    result = {}
    for name in ("ffmpeg", "ffprobe", "python3"):
        selected = shutil.which(name)
        if selected is not None:
            path = Path(selected).resolve()
            result[name] = {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
    executable = Path(sys.executable).resolve()
    result["test_python"] = {"path": str(executable), "sha256": hashlib.sha256(executable.read_bytes()).hexdigest()}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", choices=("1", "2", "3"), help="Omit for the complete suite")
    parser.add_argument("--label", default="regression")
    parser.add_argument("--output", type=Path, default=ROOT / "evidence/regressions")
    args = parser.parse_args()
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}", args.label):
        parser.error("Use a short label containing letters, digits, underscores or hyphens")
    folder = args.output / (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + args.label + "-" + str(os.getpid()))
    folder.mkdir(parents=True, exist_ok=False)
    before = inputs()
    tools_before = tool_inputs()
    xml_path, log = folder / "junit.xml", folder / "pytest.log"
    command = [sys.executable, "-m", "pytest", "-q", "--junitxml=" + str(xml_path)]
    env = dict(os.environ)
    env.pop("MAGIC_ENCODER_TEST_PHASE", None)
    if args.phase:
        env["MAGIC_ENCODER_TEST_PHASE"] = args.phase
    receipt = {"started_at": utc(), "command": command, "phase": args.phase or "all",
               "source_inputs": before, "tool_inputs": tools_before,
               "source_snapshot_sha256": hashlib.sha256(json.dumps(before, sort_keys=True).encode()).hexdigest()}
    # Preserve the exact starting inputs even if an external termination stops
    # this parent after pytest has already written its completed JUnit result.
    (folder / "run-start.json").write_text(json.dumps(receipt, indent=2) + "\n")
    started = time.monotonic()
    with log.open("w", encoding="utf-8") as stream:
        result = subprocess.run(command, cwd=ROOT, env=env, stdout=stream, stderr=subprocess.STDOUT)
    after = inputs()
    tools_after = tool_inputs()
    receipt.update(finished_at=utc(), elapsed_seconds=time.monotonic() - started, pytest_exit_code=result.returncode,
                   inputs_unchanged=before == after and tools_before == tools_after,
                   tool_inputs_unchanged=tools_before == tools_after,
                   log_sha256=hashlib.sha256(log.read_bytes()).hexdigest())
    try:
        suites = list(ET.parse(xml_path).iter("testsuite"))
        counts = {key: sum(int(s.get(key, 0)) for s in suites) for key in ("tests", "failures", "errors", "skipped")}
        counts["passed"] = counts["tests"] - counts["failures"] - counts["errors"] - counts["skipped"]
        receipt["counts"] = counts
        receipt["junit_sha256"] = hashlib.sha256(xml_path.read_bytes()).hexdigest()
    except (OSError, ET.ParseError, ValueError) as exc:
        receipt["result_parse_error"] = str(exc)
    if not receipt["inputs_unchanged"]:
        receipt["changed_inputs"] = [p for p in sorted(before.keys() | after.keys()) if before.get(p) != after.get(p)]
        if tools_before != tools_after:
            receipt["changed_tool_inputs"] = tools_after
        receipt["status"] = "source_changed_restart_required"
    else:
        receipt["status"] = "passed" if result.returncode == 0 and receipt.get("counts", {}).get("tests", 0) > 0 else "failed"
    (folder / "receipt.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(json.dumps({"status": receipt["status"], "counts": receipt.get("counts"), "receipt": str(folder / "receipt.json")}), flush=True)
    return 0 if receipt["status"] == "passed" else 75 if not receipt["inputs_unchanged"] else result.returncode or 1


if __name__ == "__main__":
    raise SystemExit(main())
