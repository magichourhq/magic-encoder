# Reading the validation evidence

The validation reporter summarizes existing local receipts. It runs no encoder,
network request, installation or test. It never edits original receipts or renews
their validation timestamps. The report's snapshot time means only when those
files were read. It does not establish release acceptance.

From the repository root, with Python 3.10 or newer:

```bash
python3 scripts/validation_report.py
python3 scripts/validation_report.py --format json > evidence/validation-report.json
python3 scripts/validation_report.py --format markdown > evidence/validation-report.md
python3 -m pytest tests/test_validation_report.py -q
```

The reporter uses only the Python standard library. Its focused regression tests
need pytest and use temporary synthetic receipts, without media or encoder mocks.
Use `--root /absolute/path/to/magic-encoder` to inspect another local copy. JSON
and Markdown are separate snapshots when commands run at different times.

Each completed pass/fail line in `evidence/stress*/run-*/receipts.jsonl` is one
case attempt. Attempt totals include failed discoveries, deliberate failure
reproductions, explicit repair replays and verification replays. Replays do not remove failures from
the historical denominator. The report separates varied-queue, reproduction,
repair, verification and other stress lanes. Observed output counts include only passing case
attempts and are a separate measure from case attempts.

Unique phase/seed pairs are reported separately from unique complete input
profiles. Two runs of the same seed can generate different inputs after generator
changes. For every historically failed phase/seed, the reporter compares every
field in the complete profile against later passing receipts from explicitly
named `stress-repair-*` and `stress-replay-*` lanes. It records changed field paths,
both profile hashes and the replay kind. A repair replay keeps the original
`matching_repair_pass_recorded` criteria: the full profile, runner hash and
generator/verifier tool versions must match. The compared core hashes and their
equality are also shown. This record describes a passing replay from an explicit
repair lane; it does not establish causality by itself.

A `stress-replay-*` lane is an **unchanged-source verification replay**, never a
software repair. Its separate `matching_verification_pass_recorded` field requires
the full profile, core hash, runner hash, candidate tool versions and
generator/independent-verifier tool versions all to match. Missing tool or core
identities do not satisfy the comparison. A matching verification replay never
sets `matching_repair_pass_recorded`. The Markdown failure table shows repair and
same-source verification passes in separate columns. All failed attempts remain
in the denominator, including a timeout followed by an unchanged-source pass.
That pass does not prove an environment diagnosis or why the timeout occurred.
Changed profiles, sources, runners or tools remain visible and require separate
review; equal seeds or passing output alone are insufficient. Equal recorded tool
versions do not prove tool binary identity, and equal profiles do not prove exact
media byte identity.

All completed attempts retain their recorded core and runner SHA256 values.
Version cohorts show whether those hashes match the current source. Where a run
records retained tested-source snapshots, the reporter checks those bytes against
the recorded hashes. A missing snapshot is disclosed, without invalidating the
existence of a historical receipt or pretending its exact source was recovered.

A run with no final `finished_at` and `stopped_reason` is **unfinalized**. This does
not prove a process is currently running. Only complete JSONL lines are counted;
an unterminated final line is excluded as potentially still being written.
Malformed complete lines and summary/receipt count disagreements are reported as
limitations. Files can change during a live snapshot, so an in-flight case can
appear in the next report. The summary never invents missing cases from seed
ranges or cached totals.

The global build clock is read from `evidence/build-clock.json`. Its real elapsed
and remaining wall time are calculated at the snapshot time. Elapsed time alone
never marks work finished. A recorded finish must satisfy the 43,200-second guard
using its recorded finish timestamp and elapsed duration. The pre-build spec and
fixture-truth hashes are compared with the current files. The reporter leaves
delivery acceptance unassessed even when the timing guard is satisfied.

Package evidence starts with `evidence/packaging/build-receipt.json`, rather than
the existence of an archive. It checks the actual archive SHA256 and every frozen
application source hash, including newly added application modules absent from
the old freeze. Offline receipts preserve their original timestamps. A receipt
counts as proof for the current source only when it records a completed,
successful, network-disabled run against the exact current artifact, its listed
supporting files still match their hashes, and the artifact's frozen source
matches current source. A provisional package can have a genuine past offline
pass while remaining stale relative to today's code. This scope does not claim
other platforms, proprietary preset compatibility or a complete legal audit.
