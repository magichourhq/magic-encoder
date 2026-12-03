#!/usr/bin/env python3
"""Read existing local validation receipts without running or modifying a check.

This is an evidence index, not a release gate. A case is one completed JSONL
receipt, including failed attempts and explicit replays. A seed alone does not
identify the same generated input when the full recorded profile has changed.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False)


def relative(path, root):
    return str(path.relative_to(root))


def timestamp(value):
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError("Receipt timestamps must include a timezone")
    return parsed.timestamp()


def local_path(root, value):
    """Receipts may name only files inside this repository."""
    candidate = Path(value)
    if not candidate.is_absolute():
        candidate = root / candidate
    resolved = candidate.resolve()
    if not resolved.is_relative_to(root.resolve()):
        raise ValueError("Receipt path is outside the selected repository")
    return resolved


def read_json(path, notes):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError) as error:
        notes.append(f"Could not snapshot {path.name}: {type(error).__name__}")
        return None


def changed_paths(left, right, prefix="$", limit=30):
    """Compare every profile field; retain a bounded list of changed paths."""
    changes = []

    def visit(a, b, at):
        if type(a) is not type(b):
            changes.append(at)
        elif isinstance(a, dict):
            for key in sorted(a.keys() | b.keys()):
                if key not in a or key not in b:
                    changes.append(f"{at}.{key}")
                else:
                    visit(a[key], b[key], f"{at}.{key}")
        elif isinstance(a, list):
            for index in range(max(len(a), len(b))):
                if index >= len(a) or index >= len(b):
                    changes.append(f"{at}[{index}]")
                else:
                    visit(a[index], b[index], f"{at}[{index}]")
        elif a != b:
            changes.append(at)

    visit(left, right, prefix)
    return {"count": len(changes), "paths": changes[:limit], "truncated": len(changes) > limit}


def read_receipts(path, root, notes):
    try:
        source = path.open("rb")
    except OSError as error:
        notes.append(f"{relative(path, root)} unavailable: {type(error).__name__}")
        return []
    result = []
    with source:
        for index, line in enumerate(source, 1):
            if not line.strip():
                continue
            # An unterminated final record may still be growing, even if it parses.
            if not line.endswith(b"\n"):
                notes.append(f"{relative(path, root)}:{index}: in-progress final line excluded")
                continue
            try:
                record = json.loads(line)
                if not isinstance(record, dict) or record.get("outcome") not in ("pass", "fail"):
                    raise ValueError("not a completed pass/fail receipt")
                if (type(record.get("phase")) is not int or type(record.get("seed")) is not int
                        or not isinstance(record.get("profile"), dict)
                        or not record.get("finished_at")):
                    raise ValueError("missing completed case identity/profile")
                timestamp(record["started_at"])
                timestamp(record["finished_at"])
                profile_hash = hashlib.sha256(canonical(record["profile"]).encode()).hexdigest()
                outputs = len(record.get("observations", {}).get("outputs", []))
            except (KeyError, UnicodeError, ValueError, TypeError):
                notes.append(f"{relative(path, root)}:{index}: invalid receipt excluded; denominator is incomplete")
                continue
            # Keep exact profiles for replay comparisons, without retaining media
            # observations, tracebacks or resources from every long-running case.
            result.append({key: record.get(key) for key in
                           ("phase", "seed", "outcome", "started_at", "finished_at", "profile", "source_sha256")})
            result[-1].update(receipt=f"{relative(path, root)}:{index}",
                              profile_sha256=profile_hash, observed_outputs=outputs)
    return result


def lane_kind(name):
    if name.startswith("stress-repair-"):
        return "explicit_repair_replay"
    if name.startswith("stress-replay-"):
        return "explicit_verification_replay"
    if name.startswith("stress-repro-"):
        return "explicit_failure_reproduction"
    if name in ("stress-phase1", "stress-phase2", "stress-phase3"):
        return "varied_queue"
    return "other_stress"


def count_cases(cases):
    outcomes = Counter(case["outcome"] for case in cases)
    return {"completed_attempts": len(cases), "passed": outcomes["pass"],
            "failed": outcomes["fail"],
            "observed_outputs_in_passing_attempts": sum(
                case["observed_outputs"]
                for case in cases if case["outcome"] == "pass")}


def stress_report(root):
    notes, runs, all_cases = [], [], []
    # Include receipt-only runs whose summary is missing or temporarily unreadable.
    run_dirs = sorted({path.parent for pattern in ("summary.json", "receipts.jsonl")
                       for path in root.glob(f"evidence/stress*/run-*/{pattern}")})
    for directory in run_dirs:
        summary_path = directory / "summary.json"
        summary = read_json(summary_path, notes) if summary_path.exists() else None
        summary = summary if isinstance(summary, dict) else {}
        cases = read_receipts(directory / "receipts.jsonl", root, notes)
        kind = lane_kind(directory.parent.name)
        for case in cases:
            case["lane_kind"] = kind
            case["run"] = relative(directory, root)
            case["generator_tools"] = summary.get("generator_and_independent_verifier_tools")
            case["candidate_tools"] = summary.get("candidate_tools")
        counts = count_cases(cases)
        finished = bool(summary.get("finished_at") and summary.get("stopped_reason"))
        declared_counts = {"passed": summary.get("cases_passed"), "failed": summary.get("cases_failed")}
        count_match = all(declared_counts[key] == counts[key] for key in ("passed", "failed"))
        if summary and not count_match:
            notes.append(f"{relative(directory, root)}: summary/receipt counts differ; "
                         "report uses complete receipt lines and does not infer missing cases")
        snapshots = {}
        for name, expected in summary.get("source_sha256", {}).items():
            snapshot_name = summary.get("source_snapshots", {}).get(name)
            if not snapshot_name:
                snapshots[name] = {"state": "not_recorded", "expected_sha256": expected}
                continue
            try:
                snapshot = local_path(root, directory.parent / snapshot_name)
                actual = sha256(snapshot)
                snapshots[name] = {"state": "match" if actual == expected else "mismatch",
                                   "path": relative(snapshot, root), "expected_sha256": expected,
                                   "actual_sha256": actual}
            except (OSError, ValueError):
                snapshots[name] = {"state": "unavailable", "expected_sha256": expected}
        runs.append({"path": relative(directory, root), "kind": kind,
                     "state": "finished" if finished else "unfinalized",
                     "process_activity": "not checked", "phase": summary.get("phase"),
                     "started_at": summary.get("started_at"), "updated_at": summary.get("updated_at"),
                     "finished_at": summary.get("finished_at"), "stopped_reason": summary.get("stopped_reason"),
                     "next_seed": summary.get("next_seed"), "counts": counts,
                     "summary_counts": declared_counts, "summary_counts_match": count_match,
                     "source_sha256": summary.get("source_sha256", {}),
                     "source_snapshots": snapshots})
        all_cases.extend(cases)

    groups = defaultdict(list)
    versions = defaultdict(list)
    for case in all_cases:
        groups[(case["phase"], case["seed"])].append(case)
        hashes = case.get("source_sha256", {})
        versions[(hashes.get("core"), hashes.get("script"))].append(case)
    failures = []
    for (phase, seed), cases in sorted(groups.items()):
        failed = [case for case in cases if case["outcome"] == "fail"]
        if not failed:
            continue
        comparisons = []
        for failure in failed:
            for replay in cases:
                if (replay["lane_kind"] not in ("explicit_repair_replay", "explicit_verification_replay")
                        or replay["outcome"] != "pass"
                        or timestamp(replay["started_at"]) <= timestamp(failure["finished_at"])):
                    continue
                replay_kind = ("repair" if replay["lane_kind"] == "explicit_repair_replay"
                               else "verification")
                differences = changed_paths(failure["profile"], replay["profile"])
                runner_match = (failure.get("source_sha256", {}).get("script") is not None and
                                failure.get("source_sha256", {}).get("script") ==
                                replay.get("source_sha256", {}).get("script"))
                tools_match = bool(failure["generator_tools"] and
                                   failure["generator_tools"] == replay["generator_tools"])
                candidate_tools_match = bool(failure["candidate_tools"] and
                                             failure["candidate_tools"] == replay["candidate_tools"])
                core_match = bool(failure.get("source_sha256", {}).get("core") and
                                  failure.get("source_sha256", {}).get("core") ==
                                  replay.get("source_sha256", {}).get("core"))
                if differences["count"]:
                    status = f"changed_profile_not_a_{replay_kind}_proof"
                elif replay_kind == "verification" and (not runner_match or not tools_match or
                                                        not candidate_tools_match):
                    status = "matching_profile_runner_or_tools_changed"
                elif not runner_match or not tools_match:
                    status = "matching_profile_runner_or_generator_changed"
                elif replay_kind == "verification" and not core_match:
                    status = "matching_profile_runner_and_tools_core_changed"
                elif replay_kind == "verification":
                    status = "matching_profile_runner_tools_and_core_pass"
                else:
                    # Preserve the repair lane's existing profile/runner/generator
                    # criteria. A verification lane can never satisfy this field.
                    status = "matching_profile_and_runner_pass"
                comparisons.append({"failure_receipt": failure["receipt"],
                                    "passing_replay_receipt": replay["receipt"], "status": status,
                                    "replay_kind": replay_kind,
                                    "failure_profile_sha256": failure["profile_sha256"],
                                    "replay_profile_sha256": replay["profile_sha256"],
                                    "profile_differences": differences,
                                    "runner_sha256_matches": runner_match, "generator_tools_match": tools_match,
                                    "candidate_tools_match": candidate_tools_match,
                                    "core_sha_matches": core_match,
                                    "failure_core_sha256": failure.get("source_sha256", {}).get("core"),
                                    "replay_core_sha256": replay.get("source_sha256", {}).get("core")})
        failures.append({"phase": phase, "seed": seed, "failed_attempts": len(failed),
                         "failure_receipts": [case["receipt"] for case in failed],
                         "matching_repair_pass_recorded": any(c["status"] == "matching_profile_and_runner_pass"
                                                              for c in comparisons),
                         "matching_verification_pass_recorded": any(
                             c["status"] == "matching_profile_runner_tools_and_core_pass"
                             for c in comparisons),
                         "explicit_passing_replay_comparisons": comparisons})
    current_sources = {}
    for name, path in (("core", root / "magic_encoder/core.py"),
                       ("script", root / "scripts/stress_queue.py")):
        try:
            current_sources[name] = sha256(path)
        except OSError:
            current_sources[name] = None
    return {"denominator": "Completed pass/fail case attempts from complete JSONL lines. Includes replays; "
                           "historical failures are never subtracted after repair.",
            "current_source_sha256": current_sources,
            "totals": count_cases(all_cases),
            "unique_phase_seed_pairs": len(groups),
            "unique_full_profiles": len({case["profile_sha256"] for case in all_cases}),
            "unique_phase_seed_pairs_ever_failed": len(failures),
            "by_lane_kind": {kind: count_cases([case for case in all_cases if case["lane_kind"] == kind])
                             for kind in sorted({case["lane_kind"] for case in all_cases})},
            "by_cohort_state": {state: count_cases([case for case in all_cases if case["run"] in
                                  {run["path"] for run in runs if run["state"] == state}])
                                for state in ("finished", "unfinalized")},
            "tested_versions": [{"core_sha256": core, "runner_sha256": script,
                                 "matches_current_core": bool(core and core == current_sources["core"]),
                                 "matches_current_runner": bool(script and script == current_sources["script"]),
                                 "counts": count_cases(cases), "runs": sorted({c["run"] for c in cases})}
                                for (core, script), cases in sorted(versions.items(), key=lambda item: str(item[0]))],
            "failed_seed_replays": failures, "runs": runs, "notes": notes}


def clock_report(root, now):
    notes = []
    clock = read_json(root / "evidence/build-clock.json", notes)
    if not isinstance(clock, dict):
        return {"state": "unavailable", "notes": notes}
    try:
        elapsed = max(0, now.timestamp() - float(clock["started_epoch"]))
        required = float(clock["required_seconds"])
        if required != 43200 or not math.isfinite(elapsed):
            raise ValueError("invalid required time")
    except (KeyError, TypeError, ValueError):
        return {"state": "invalid_clock_receipt", "notes": notes}
    guarded_finish = False
    if clock.get("state") == "timed_work_finished":
        try:
            finished_epoch = timestamp(clock["finished_at_utc"])
            guarded_finish = (float(clock["actual_elapsed_seconds"]) >= required and
                              finished_epoch - float(clock["started_epoch"]) >= required and
                              finished_epoch <= now.timestamp())
        except (KeyError, TypeError, ValueError):
            pass
        if not guarded_finish:
            notes.append("Recorded finish does not satisfy the elapsed-time evidence guard")
    pins = []
    for filename, key in (("fixtures/spec.json", "spec_sha256"),
                          ("fixtures/truth.json", "fixture_truth_sha256")):
        expected = clock.get(key)
        try:
            actual = sha256(root / filename)
        except OSError:
            actual = None
        pins.append({"path": filename, "expected_sha256": expected, "actual_sha256": actual,
                     "match": bool(expected and actual == expected)})
    return {"state": "guarded_timed_finish_recorded" if guarded_finish else "in_progress",
            "recorded_state": clock.get("state"), "started_at_utc": clock.get("started_at_utc"),
            "earliest_finish_at_utc": clock.get("earliest_finish_at_utc"),
            "elapsed_wall_seconds_at_snapshot": round(elapsed, 3),
            "required_seconds": required, "remaining_wall_seconds": round(max(0, required - elapsed), 3),
            "current_timed_phase": min(3, int(elapsed // 14400) + 1),
            "phase3_work": "pending" if elapsed < 28800 else "acceptance not assessed by this reporter",
            "scope": "Wall time is not proof that implementation, active work or all delivery requirements passed.",
            "pins": pins, "notes": notes}


def package_report(root, receipt_path=None):
    notes = []
    receipt_path = local_path(root, receipt_path) if receipt_path is not None else root / "evidence/packaging/build-receipt.json"
    build = read_json(receipt_path, notes) if receipt_path.exists() else None
    builds = {"state": "no_build_receipt", "notes": notes, "offline_receipts": []}
    if not isinstance(build, dict):
        return builds
    builds.update(receipt=relative(receipt_path, root), recorded_finished_utc=build.get("finished_utc"),
                  receipt_claims_complete=build.get("complete") is True)
    source_matches = []
    for item in build.get("source_inputs", []):
        try:
            actual = sha256(local_path(root, item["path"]))
        except (KeyError, OSError, TypeError, ValueError):
            actual = None
        source_matches.append({"path": item.get("path"), "recorded_sha256": item.get("sha256"),
                               "current_sha256": actual,
                               "match": bool(actual and actual == item.get("sha256"))})
    builds["frozen_source_comparison"] = source_matches
    current_source_paths = {relative(path, root) for path in (root / "magic_encoder").glob("*.py")}
    current_source_paths.update(("scripts/frozen_entry.py", "scripts/magic_encoder.spec"))
    current_source_paths.update(relative(path, root) for path in
        (root / "scripts/owned_tool_launcher.c", root / "scripts/build_owned_tool.py") if path.is_file())
    builds["unrecorded_current_source_files"] = sorted(current_source_paths -
                                                       {item["path"] for item in source_matches})
    runtime_matches = []
    for item in build.get("runtime_inputs", []):
        try:
            actual = sha256(local_path(root, item["path"]))
        except (KeyError, OSError, TypeError, ValueError):
            actual = None
        runtime_matches.append({"path": item.get("path"), "recorded_sha256": item.get("sha256"),
                                "current_sha256": actual,
                                "match": bool(actual and actual == item.get("sha256"))})
    required_runtime = {relative(path, root) for path in
        (root / "vendor/bin" / name for name in ("ffmpeg", "ffprobe", "magic-encoder-owned-tool", "magic-encoder-owned-tool.build.json"))
        if path.is_file()}
    builds["runtime_input_comparison"] = runtime_matches
    builds["unrecorded_current_runtime_files"] = sorted(required_runtime - {item["path"] for item in runtime_matches})
    runtime_current = all(item["match"] for item in runtime_matches) and not builds["unrecorded_current_runtime_files"]
    source_current = (bool(source_matches) and all(item["match"] for item in source_matches)
                      and not builds["unrecorded_current_source_files"] and runtime_current)
    builds["freeze_input_identity_recorded"] = bool(build.get("freeze_input_identity"))
    builds["frozen_output_identity_recorded"] = bool(build.get("frozen_output_identity"))
    archive = build.get("archive", {})
    try:
        path = local_path(root, archive["path"])
        actual_hash = sha256(path)
    except (KeyError, OSError, TypeError, ValueError):
        actual_hash = None
    artifact_matches = bool(actual_hash and actual_hash == archive.get("sha256"))
    builds["artifact"] = {"path": archive.get("path"), "recorded_sha256": archive.get("sha256"),
                           "actual_sha256": actual_hash, "match": artifact_matches}
    builds["state"] = ("current_source_artifact_recorded" if source_current and artifact_matches and
                       build.get("complete") is True else "provisional_or_stale")
    for offline_path in sorted(root.glob("evidence/offline-install/*/receipt.json")):
        offline = read_json(offline_path, notes)
        if not isinstance(offline, dict):
            continue
        output_matches = []
        for output in offline.get("outputs", []):
            try:
                path = local_path(root, offline_path.parent / output["file"])
                actual = sha256(path)
            except (KeyError, OSError, TypeError, ValueError):
                actual = None
            output_matches.append(bool(actual and actual == output.get("sha256")))
        supporting_files_match = bool(output_matches) and all(output_matches)
        exact_artifact = bool(artifact_matches and offline.get("archive_sha256") == actual_hash)
        recorded_pass = (offline.get("complete") is True and offline.get("returncode") == 0
                         and offline.get("network") == "none" and bool(offline.get("finished_utc")))
        builds["offline_receipts"].append({"receipt": relative(offline_path, root),
            "recorded_finished_utc": offline.get("finished_utc"),
            "archive_sha256": offline.get("archive_sha256"), "receipt_records_offline_pass": recorded_pass,
            "supporting_files_match": supporting_files_match,
            "matches_current_build_artifact": exact_artifact,
            "proves_current_source_offline_install": bool(recorded_pass and supporting_files_match and
                                                           exact_artifact and source_current)})
    return builds


def report(root, now=None, *, package_receipt=None):
    root = Path(root).resolve()
    now = now or datetime.now(timezone.utc)
    return {"schema_version": 1, "snapshot_at_utc": now.isoformat(),
            "purpose": "Read-only index of existing receipts. The reporter runs no tests and renews no validation timestamps.",
            "completion": "Delivery acceptance is not assessed. A passing replay does not erase historical failures.",
            "clock": clock_report(root, now), "stress": stress_report(root),
            "package": package_report(root, package_receipt)}


def markdown(data):
    clock, stress, package = (data[key] for key in ("clock", "stress", "package"))
    totals = stress["totals"]
    lines = ["# Magic Encoder validation evidence", "", f"Receipt snapshot: {data['snapshot_at_utc']}.", "",
             f"Build clock: **{clock['state']}**. " +
             (f"{clock['elapsed_wall_seconds_at_snapshot'] / 3600:.2f} of "
              f"{clock['required_seconds'] / 3600:.2f} real hours elapsed; "
              f"{clock['remaining_wall_seconds'] / 3600:.2f} hours remain."
              if "remaining_wall_seconds" in clock else "Clock evidence unavailable."), "",
             f"Completed case attempts: **{totals['passed']} passed, {totals['failed']} failed, "
             f"{totals['completed_attempts']} total**. Includes explicit replays. "
             f"Unique phase/seed pairs: {stress['unique_phase_seed_pairs']}; "
             f"pairs that ever failed: {stress['unique_phase_seed_pairs_ever_failed']}.", "",
             "| Cohort | Completed attempts | Passed | Failed |", "| --- | ---: | ---: | ---: |"]
    for state, counts in stress["by_cohort_state"].items():
        lines.append(f"| {state} | {counts['completed_attempts']} | {counts['passed']} | {counts['failed']} |")
    lines += ["", "Unfinalized means the receipt has no final stop record. Process activity was not checked; "
              "an in-flight case is excluded until its complete receipt exists.", "",
              "| Lane | Completed attempts | Passed | Failed |", "| --- | ---: | ---: | ---: |"]
    for kind, counts in stress["by_lane_kind"].items():
        lines.append(f"| {kind} | {counts['completed_attempts']} | {counts['passed']} | {counts['failed']} |")
    if stress["failed_seed_replays"]:
        lines += ["", "| Failed phase / seed | Failed attempts | Repair replay | Same-source verification replay |",
                  "| --- | ---: | --- | --- |"]
        for failure in stress["failed_seed_replays"]:
            lines.append(f"| {failure['phase']} / {failure['seed']} | {failure['failed_attempts']} | "
                         f"{'Recorded' if failure['matching_repair_pass_recorded'] else 'Not recorded'} | "
                         f"{'Recorded' if failure['matching_verification_pass_recorded'] else 'Not recorded'} |")
        lines += ["", "A verification replay requires the same full profile, core, runner and recorded candidate "
                  "and generator/verifier tool versions. It records a later pass without claiming a software repair "
                  "or establishing why the earlier attempt failed."]
    pin_state = all(pin["match"] for pin in clock.get("pins", [])) and bool(clock.get("pins"))
    verified_current = sum(row["proves_current_source_offline_install"] for row in package["offline_receipts"])
    lines += ["", f"Pre-build spec and fixture-truth hashes: {'match' if pin_state else 'unavailable or changed'}.", "",
              f"Package: **{package['state']}**. Current-source offline-install proofs: {verified_current}. "
              "Exact artifact hashes, frozen source differences and original offline timestamps are in the JSON report.", "",
              f"Phase 3 work: {clock.get('phase3_work', 'unknown')}. Delivery acceptance is not assessed here. "
              "Wall time, file existence and a passing replay do not prove all requested work passed."]
    notes = clock.get("notes", []) + stress["notes"] + package["notes"]
    if notes:
        lines += ["", "Snapshot limitations:", ""] + [f"- {note}" for note in notes]
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--format", choices=("json", "markdown"), default="markdown")
    parser.add_argument("--package-receipt", type=Path,
                        help="Exact final build receipt inside the selected root; default preserves historical fixed-path behavior")
    args = parser.parse_args()
    try:
        data = report(args.root, package_receipt=args.package_receipt)
    except ValueError as exc:
        parser.error(str(exc))
    sys.stdout.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n"
                     if args.format == "json" else markdown(data))


if __name__ == "__main__":
    main()
