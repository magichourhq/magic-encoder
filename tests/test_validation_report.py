"""Evidence accounting tests use only temporary synthetic receipt files."""
from datetime import datetime, timezone
import importlib.util
import json
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/validation_report.py"
SPEC = importlib.util.spec_from_file_location("validation_report", SCRIPT)
validation = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(validation)
NOW = datetime(2026, 12, 2, 10, 34, 48, tzinfo=timezone.utc)


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def make_root(tmp_path):
    for name, data in (("fixtures/spec.json", b'{"fps":30}'),
                       ("fixtures/truth.json", b'{"synthetic":true}'),
                       ("magic_encoder/core.py", b"# current core\n"),
                       ("scripts/stress_queue.py", b"# current runner\n"),
                       ("scripts/frozen_entry.py", b"# entry\n"),
                       ("scripts/magic_encoder.spec", b"# spec\n")):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    write_json(tmp_path / "evidence/build-clock.json", {
        "started_epoch": NOW.timestamp() - 7200, "required_seconds": 43200,
        "started_at_utc": "2026-12-02T08:34:48+00:00",
        "earliest_finish_at_utc": "2026-12-02T20:34:48+00:00",
        "state": "implementing_and_testing",
        "spec_sha256": validation.sha256(tmp_path / "fixtures/spec.json"),
        "fixture_truth_sha256": validation.sha256(tmp_path / "fixtures/truth.json")})
    return tmp_path


def case(seed=5, outcome="fail", hour=9, width=180, core="a", runner="b"):
    return {"phase": 1, "seed": seed, "outcome": outcome,
            "started_at": f"2026-12-02T{hour:02d}:01:00+00:00",
            "finished_at": f"2026-12-02T{hour:02d}:02:00+00:00",
            "profile": {"seed": seed, "sources": [{"width": width, "fps": 30}],
                        "presets": [{"fps": 25}], "mode": "normal"},
            "source_sha256": {"core": core * 64, "script": runner * 64},
            "observations": {"outputs": [{"sha256": "c" * 64}]}}


def run(root, name, cases, finished=True, summary_counts=None):
    directory = root / "evidence" / name / "run-001"
    directory.mkdir(parents=True)
    (directory / "receipts.jsonl").write_text("".join(json.dumps(c) + "\n" for c in cases))
    counts = summary_counts or {"passed": sum(c["outcome"] == "pass" for c in cases),
                                "failed": sum(c["outcome"] == "fail" for c in cases)}
    summary = {"phase": 1, "cases_passed": counts["passed"], "cases_failed": counts["failed"],
               "source_sha256": cases[0]["source_sha256"] if cases else {},
               "candidate_tools": {"ffmpeg": "candidate-test-version", "ffprobe": "candidate-test-version"},
               "generator_and_independent_verifier_tools": {"ffmpeg": "system-test-version"}}
    if finished:
        summary.update(finished_at="2026-12-02T09:02:00+00:00", stopped_reason="case_limit")
    write_json(directory / "summary.json", summary)
    return directory


def test_historical_attempts_and_unique_failure_are_not_erased_by_repair(tmp_path):
    root = make_root(tmp_path)
    run(root, "stress-phase1", [case(), case(seed=6, outcome="pass")])
    run(root, "stress-repro-problem", [case(hour=10)])
    run(root, "stress-repair-problem", [case(outcome="pass", hour=11, core="d")])
    data = validation.report(root, NOW)["stress"]
    assert data["totals"] == {"completed_attempts": 4, "passed": 2, "failed": 2,
                              "observed_outputs_in_passing_attempts": 2}
    assert data["unique_phase_seed_pairs"] == 2
    assert data["unique_phase_seed_pairs_ever_failed"] == 1
    assert data["by_lane_kind"]["explicit_failure_reproduction"]["failed"] == 1
    failure = data["failed_seed_replays"][0]
    assert failure["failed_attempts"] == 2
    assert failure["matching_repair_pass_recorded"]
    assert len(failure["explicit_passing_replay_comparisons"]) == 2
    assert len(data["tested_versions"]) == 2


def test_same_seed_with_changed_full_input_profile_cannot_prove_repair(tmp_path):
    root = make_root(tmp_path)
    run(root, "stress-phase1", [case()])
    run(root, "stress-repair-problem", [case(outcome="pass", hour=10, width=216)])
    failure = validation.report(root, NOW)["stress"]["failed_seed_replays"][0]
    assert not failure["matching_repair_pass_recorded"]
    comparison = failure["explicit_passing_replay_comparisons"][0]
    assert comparison["status"] == "changed_profile_not_a_repair_proof"
    assert comparison["profile_differences"]["paths"] == ["$.sources[0].width"]
    assert comparison["failure_profile_sha256"] != comparison["replay_profile_sha256"]


def test_changed_runner_is_disclosed_even_when_full_profile_matches(tmp_path):
    root = make_root(tmp_path)
    run(root, "stress-phase1", [case()])
    run(root, "stress-repair-problem", [case(outcome="pass", hour=10, runner="e")])
    failure = validation.report(root, NOW)["stress"]["failed_seed_replays"][0]
    assert not failure["matching_repair_pass_recorded"]
    comparison = failure["explicit_passing_replay_comparisons"][0]
    assert comparison["status"] == "matching_profile_runner_or_generator_changed"
    assert comparison["profile_differences"]["count"] == 0
    assert not comparison["runner_sha256_matches"]


def test_same_source_verification_replay_is_distinct_from_repair_and_keeps_failure(tmp_path):
    root = make_root(tmp_path)
    run(root, "stress-phase1", [case()])
    run(root, "stress-replay-timeout", [case(outcome="pass", hour=10)])
    report = validation.report(root, NOW)
    stress = report["stress"]
    assert stress["totals"]["completed_attempts"] == 2
    assert stress["totals"]["failed"] == 1
    assert stress["totals"]["passed"] == 1
    assert stress["by_lane_kind"]["explicit_verification_replay"]["passed"] == 1
    failure = stress["failed_seed_replays"][0]
    assert failure["matching_verification_pass_recorded"]
    assert not failure["matching_repair_pass_recorded"]
    comparison = failure["explicit_passing_replay_comparisons"][0]
    assert comparison["replay_kind"] == "verification"
    assert comparison["status"] == "matching_profile_runner_tools_and_core_pass"
    assert comparison["core_sha_matches"]
    assert comparison["runner_sha256_matches"]
    assert comparison["generator_tools_match"]
    assert comparison["candidate_tools_match"]
    text = validation.markdown(report)
    assert "Repair replay | Same-source verification replay" in text
    assert "| 1 / 5 | 1 | Not recorded | Recorded |" in text
    assert "without claiming a software repair" in text


@pytest.mark.parametrize("change, expected_status", [
    ("profile", "changed_profile_not_a_verification_proof"),
    ("runner", "matching_profile_runner_or_tools_changed"),
    ("generator_tools", "matching_profile_runner_or_tools_changed"),
    ("candidate_tools", "matching_profile_runner_or_tools_changed"),
    ("missing_candidate_tools", "matching_profile_runner_or_tools_changed"),
    ("missing_generator_tools", "matching_profile_runner_or_tools_changed"),
    ("core", "matching_profile_runner_and_tools_core_changed"),
    ("missing_core", "matching_profile_runner_and_tools_core_changed"),
])
def test_verification_requires_same_full_profile_sources_and_both_tool_sets(tmp_path, change,
                                                                           expected_status):
    root = make_root(tmp_path)
    run(root, "stress-phase1", [case()])
    replay = case(outcome="pass", hour=10)
    if change == "profile":
        replay["profile"]["sources"][0]["width"] = 216
    elif change in ("runner", "core"):
        replay["source_sha256"]["script" if change == "runner" else "core"] = "d" * 64
    elif change == "missing_core":
        del replay["source_sha256"]["core"]
    directory = run(root, "stress-replay-timeout", [replay])
    summary_path = directory / "summary.json"
    summary = json.loads(summary_path.read_text())
    tool_key = {"generator_tools": "generator_and_independent_verifier_tools",
                "candidate_tools": "candidate_tools",
                "missing_generator_tools": "generator_and_independent_verifier_tools",
                "missing_candidate_tools": "candidate_tools"}.get(change)
    if tool_key:
        if change.startswith("missing_"):
            del summary[tool_key]
        else:
            summary[tool_key]["ffmpeg"] = "changed-version"
        write_json(summary_path, summary)
    failure = validation.report(root, NOW)["stress"]["failed_seed_replays"][0]
    assert not failure["matching_verification_pass_recorded"]
    assert not failure["matching_repair_pass_recorded"]
    comparison = failure["explicit_passing_replay_comparisons"][0]
    assert comparison["replay_kind"] == "verification"
    assert comparison["status"] == expected_status


def test_repair_and_verification_matches_are_recorded_independently(tmp_path):
    root = make_root(tmp_path)
    run(root, "stress-phase1", [case()])
    run(root, "stress-replay-timeout", [case(outcome="pass", hour=10)])
    run(root, "stress-repair-problem", [case(outcome="pass", hour=11, core="d")])
    failure = validation.report(root, NOW)["stress"]["failed_seed_replays"][0]
    assert failure["matching_repair_pass_recorded"]
    assert failure["matching_verification_pass_recorded"]
    comparisons = {item["replay_kind"]: item for item in failure["explicit_passing_replay_comparisons"]}
    assert comparisons["repair"]["status"] == "matching_profile_and_runner_pass"
    assert not comparisons["repair"]["core_sha_matches"]
    assert comparisons["verification"]["core_sha_matches"]


def test_verification_pass_must_start_after_failure_finished(tmp_path):
    root = make_root(tmp_path)
    run(root, "stress-phase1", [case(hour=10)])
    run(root, "stress-replay-before", [case(outcome="pass", hour=9)])
    failure = validation.report(root, NOW)["stress"]["failed_seed_replays"][0]
    assert not failure["matching_verification_pass_recorded"]
    assert not failure["matching_repair_pass_recorded"]
    assert failure["explicit_passing_replay_comparisons"] == []


def test_unfinalized_cohort_counts_only_complete_receipts_and_preserves_timestamps(tmp_path):
    root = make_root(tmp_path)
    directory = run(root, "stress-phase1", [case(outcome="pass")], finished=False,
                    summary_counts={"passed": 0, "failed": 0})
    with (directory / "receipts.jsonl").open("ab") as stream:
        stream.write(b'{"seed":6,"outcome":"p')
    before = {path: path.read_bytes() for path in directory.iterdir()}
    data = validation.report(root, NOW)
    assert data["stress"]["by_cohort_state"]["unfinalized"]["passed"] == 1
    assert data["stress"]["by_cohort_state"]["finished"]["completed_attempts"] == 0
    assert data["stress"]["runs"][0]["process_activity"] == "not checked"
    assert any("in-progress final line excluded" in note for note in data["stress"]["notes"])
    assert any("counts differ" in note for note in data["stress"]["notes"])
    assert before == {path: path.read_bytes() for path in directory.iterdir()}
    assert "Unfinalized" in validation.markdown(data)


@pytest.mark.parametrize("unfinished_line", [b'{"bad":true}\n', b'{broken}\n'])
def test_invalid_complete_lines_do_not_become_passes(tmp_path, unfinished_line):
    root = make_root(tmp_path)
    directory = run(root, "stress-phase1", [case()])
    with (directory / "receipts.jsonl").open("ab") as stream:
        stream.write(unfinished_line)
    data = validation.report(root, NOW)["stress"]
    assert data["totals"]["completed_attempts"] == 1
    assert any("denominator is incomplete" in note for note in data["notes"])


def test_clock_requires_valid_guarded_finish_and_preserves_pinned_hashes(tmp_path):
    root = make_root(tmp_path)
    data = validation.report(root, NOW)["clock"]
    assert data["state"] == "in_progress"
    assert data["remaining_wall_seconds"] == 36000
    assert data["phase3_work"] == "pending"
    assert all(pin["match"] for pin in data["pins"])
    clock_path = root / "evidence/build-clock.json"
    clock = json.loads(clock_path.read_text())
    clock.update(state="timed_work_finished", actual_elapsed_seconds=43200,
                 finished_at_utc="2026-12-02T10:34:48+00:00")
    write_json(clock_path, clock)
    (root / "fixtures/spec.json").write_text('{"fps":25}')
    data = validation.report(root, NOW)["clock"]
    assert data["state"] == "in_progress"
    assert data["pins"][0]["match"] is False
    assert data["notes"]
    clock.update(actual_elapsed_seconds=43201, finished_at_utc="2026-12-02T20:34:49+00:00")
    write_json(clock_path, clock)
    later = datetime(2026, 12, 2, 20, 35, tzinfo=timezone.utc)
    assert validation.report(root, later)["clock"]["state"] == "guarded_timed_finish_recorded"


def make_package_receipts(root):
    archive = root / "dist/package.tar.gz"
    archive.parent.mkdir()
    archive.write_bytes(b"synthetic package bytes, not executable")
    frozen_paths = ["magic_encoder/core.py", "scripts/frozen_entry.py", "scripts/magic_encoder.spec"]
    write_json(root / "evidence/packaging/build-receipt.json", {
        "complete": True, "finished_utc": "2026-12-02T09:00:00+00:00",
        "source_inputs": [{"path": p, "sha256": validation.sha256(root / p)} for p in frozen_paths],
        "archive": {"path": str(archive), "sha256": validation.sha256(archive)}})
    output = root / "evidence/offline-install/example/export.json"
    output.parent.mkdir(parents=True)
    output.write_text('{"all_complete":true}')
    write_json(output.parent / "receipt.json", {
        "complete": True, "returncode": 0, "network": "none",
        "finished_utc": "2026-12-02T09:10:00+00:00", "archive_sha256": validation.sha256(archive),
        "outputs": [{"file": output.name, "sha256": validation.sha256(output)}]})
    return archive, output


def test_offline_receipt_must_match_exact_artifact_supporting_files_and_frozen_source(tmp_path):
    root = make_root(tmp_path)
    archive, output = make_package_receipts(root)
    data = validation.report(root, NOW)["package"]
    assert data["state"] == "current_source_artifact_recorded"
    assert data["offline_receipts"][0]["proves_current_source_offline_install"]
    assert data["offline_receipts"][0]["recorded_finished_utc"] == "2026-12-02T09:10:00+00:00"
    (root / "magic_encoder/core.py").write_text("# changed core\n")
    data = validation.report(root, NOW)["package"]
    assert data["state"] == "provisional_or_stale"
    assert data["offline_receipts"][0]["matches_current_build_artifact"]
    assert not data["offline_receipts"][0]["proves_current_source_offline_install"]
    archive.write_bytes(b"different package bytes")
    data = validation.report(root, NOW)["package"]
    assert not data["offline_receipts"][0]["matches_current_build_artifact"]
    output.write_text("changed supporting output")
    assert not validation.report(root, NOW)["package"]["offline_receipts"][0]["supporting_files_match"]


def test_new_application_source_file_absent_from_freeze_makes_package_stale(tmp_path):
    root = make_root(tmp_path)
    make_package_receipts(root)
    (root / "magic_encoder/presets.py").write_text("# newly added source\n")
    data = validation.report(root, NOW)["package"]
    assert data["unrecorded_current_source_files"] == ["magic_encoder/presets.py"]
    assert data["state"] == "provisional_or_stale"


def test_archive_existence_without_build_receipt_does_not_prove_any_check(tmp_path):
    root = make_root(tmp_path)
    (root / "dist").mkdir()
    (root / "dist/package.tar.gz").write_bytes(b"exists")
    data = validation.report(root, NOW)["package"]
    assert data["state"] == "no_build_receipt"
    assert data["offline_receipts"] == []


def test_explicit_final_receipt_requires_owned_helper_source_and_actual_runtime_identity(tmp_path):
    root = make_root(tmp_path)
    make_package_receipts(root)
    old = root / "evidence/packaging/build-receipt.json"
    final = root / "evidence/packaging/unique-final/build-receipt.json"
    helper_source = root / "scripts/owned_tool_launcher.c"
    helper_source.write_text("/* original helper source */\n")
    helper = root / "vendor/bin/magic-encoder-owned-tool"
    helper.parent.mkdir(parents=True)
    helper.write_bytes(b"authored test ELF identity placeholder")
    build = json.loads(old.read_text())
    write_json(final, build)
    data = validation.report(root, NOW, package_receipt=final)["package"]
    assert data["state"] == "provisional_or_stale"
    assert data["unrecorded_current_source_files"] == ["scripts/owned_tool_launcher.c"]
    assert data["unrecorded_current_runtime_files"] == ["vendor/bin/magic-encoder-owned-tool"]
    build["source_inputs"].append({"path": "scripts/owned_tool_launcher.c", "sha256": validation.sha256(helper_source)})
    build["runtime_inputs"] = [{"path": "vendor/bin/magic-encoder-owned-tool", "sha256": validation.sha256(helper)}]
    write_json(final, build)
    data = validation.report(root, NOW, package_receipt=final)["package"]
    assert data["state"] == "current_source_artifact_recorded"
    assert data["receipt"] == "evidence/packaging/unique-final/build-receipt.json"
    helper.write_bytes(b"different helper bytes")
    data = validation.report(root, NOW, package_receipt=final)["package"]
    assert data["state"] == "provisional_or_stale"
    assert data["runtime_input_comparison"][0]["match"] is False


def test_changed_required_duration_cannot_lower_twelve_hour_guard(tmp_path):
    root = make_root(tmp_path)
    path = root / "evidence/build-clock.json"
    clock = json.loads(path.read_text())
    clock.update(required_seconds=1, state="timed_work_finished", actual_elapsed_seconds=7200,
                 finished_at_utc=NOW.isoformat())
    write_json(path, clock)
    data = validation.report(root, NOW)
    assert data["clock"]["state"] == "invalid_clock_receipt"
    assert "Clock evidence unavailable" in validation.markdown(data)
