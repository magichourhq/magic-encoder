# Recovering a local batch

The Linux build executes ordinary FFmpeg and ffprobe tools through an original
GPL C launcher. It arms a parent-death signal and verifies the owning process and
actual creating thread with their Linux start identities before replacing itself
with the exact local tool. Both native preview paths use the same protection.
The source build needs a local C compiler once:

```sh
python3 scripts/build_owned_tool.py
```

The portable build includes the launcher; exact-archive offline acceptance is a
separate check. A missing, privileged or unusable launcher produces an actionable
error. Source execution currently requires Linux; the binary target is Ubuntu
24.04 ARM64.
Protection applies to the direct ordinary media executable. It does not claim
control over arbitrary descendants or untested operating systems.

Queue settings, source facts, authored fixes and approval are stored in SQLite.
An interrupted running or checking item returns to pending. Its next run
revalidates the approved source and caption bytes. A checked staging directory
is retired only when its exact generated job/UUID name and a matching source
attempt marker or verified checked receipt establish ownership. Foreign markers,
malformed receipts, symbolic links and uncertain folders are preserved.

Export writes media, captions and a checked receipt in a separate stage. The
queue saves the expected hashes and completion identity before atomically moving
the stage into its new final job folder. Reopening an interrupted commit accepts
that final folder only when the saved identities, actual media and caption bytes,
receipt, passing verification and frozen approved cues agree. Otherwise the item
returns to pending if no final folder exists, or fails with its occupied files
preserved. A valid completed row is not rewritten or given a new inspection time
merely because its committed hashes still match.

New commits also freeze the receipt's complete SHA-256. Earlier valid receipts
remain readable using the already saved job, source, media, caption and completion
identities. A full fresh delivery check is a separate dated observation; it may
update the current verification without rewriting the original commit receipt.

A changed, missing or linked completed artifact fails only its queue item on
reopen. Its former passing verification is replaced by an integrity failure.
Retry allocates a fresh sibling job folder and retains the old path, including a
linked job folder or linked media and their detached targets. A linked shared
destination folder is rejected instead of followed. Retained former files may
make the delivery folder fail its inventory check even when every current output
passes. The explicit current-outputs-only package action records those exclusions.

The automated suite includes actual source/caption preservation, receipt-damage
and retry cases, real parent-only death during video-frame, audio-timeline and PCM
inspection, and six forwarded real persistence crash barriers. The standalone
proof commands retain exact source/tool identities, actual observed bytes,
independently decoded outputs, hashes, mtimes and exact process reaping:

```sh
python3 scripts/prove_owned_inspection.py --expect-fixed
python3 scripts/prove_commit_boundaries.py --expect-fixed
```

Actual shipping integration proof is retained in these receipts:

- [Nine automated tests, all passing](../evidence/recovery-regression/run-20261202T163710Z-38706ed4/receipt.json), 131.29 seconds, exact policy-six snapshot inputs unchanged. The tests cover eleven distinct artifact-damage conditions, preserved successful neighbors, fresh retry paths, checked and attempt-owned stages, foreign stages, all three inspection paths and all six commit barriers.
- [Six forwarded real commit barriers](../evidence/commit-boundaries/run-20261202T163645Z-1497782/receipt.json), twelve independently decoded resumed outputs, no old proven stages left, and all 228 captured owner/tool start identities absent. One additional quick tool exited before its identity read; all 229 recorded numeric PIDs are absent. The real media child died after killing only its owner, without a cleanup signal.
- [Actual video-frame, audio-timeline and PCM owner-death checks](../evidence/owned-inspection-death/run-20261202T163545Z-b19ce147/receipt.json). Each actual decoder produced bytes and was stopped at its real inspection command. Killing only the owner killed and reaped the exact child without another signal.
- [Both native preview owner-death cases and ordinary rendering](../evidence/phase3-preparation/native-preview-parent-death/run-20261202T163545Z-bf989e/receipt.json). Both held preview tools died without a cleanup signal. Separate normal source/proposed previews produced real 48,974-byte PPM frames and visible upright arrow/blue panels, with no QProcess warning. The held crash barriers themselves had zero stdout bytes, so they establish lifetime protection before a rendered frame was observed.
- [Canonical real campaign corruption and retry cases](../evidence/phase3-preparation/actual-recovery-baseline/run-20261202T163735Z-1506611/receipt.json), including modified media, modified captions, missing media, linked media, linked receipt and modified receipt. Each damaged row failed alone, retained all altered artifacts, retried to another path and passed current-item and independent media checks.
- [A genuine pre-upgrade completed project](../evidence/legacy-commit-upgrade/run-20261202T163623Z-8db56dfd/receipt.json) reopened with its exact DB job payload bytes and all original and delivered media, caption and receipt bytes, modes and mtimes unchanged. It had no new receipt-hash fields to reconstruct.
- [Actual helper build](../evidence/owned-tool-build/20261202T163501Z-26e22e8e/receipt.json), source/compiler/ELF hashes and actual loader dependencies.

These are source-snapshot integration results. Later full-suite and exact frozen
archive acceptance remain separate receipts. The initial six-barrier invocation
with a relative custom output path failed in the harness before observing its
crash state. Its receipt is retained; resolving that output path repaired the
harness and the subsequent six-barrier run above passed.

A process-group kill is a different test and is not counted as parent-only
protection. Frozen PID 1 interruption proves persisted resume in a fresh
container; namespace shutdown itself does not independently prove orphan
protection.
