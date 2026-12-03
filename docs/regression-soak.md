# Generative real-queue regression

`scripts/stress_queue.py` is a Linux test runner for sustained testing with real FFmpeg processes and the same durable queue as the app. It uses Python's standard library. Development source generation requires system FFmpeg with lavfi; independent verification uses system FFmpeg/ffprobe. Candidate exports use the actual bundled app tools. The shipping runtime does not need lavfi. The receipt records both tool versions separately. No network service, account, customer footage or paid component is involved. All test pictures are original generated rectangles, and all audio is synthesized tones. Generated test assets are CC0-1.0.

Run a bounded set:

```sh
python3 scripts/stress_queue.py --phase 1 --seed 202612020000 --cases 20 --output evidence/stress
```

Run until a real wall-clock boundary by supplying its UTC Unix epoch:

```sh
python3 scripts/stress_queue.py --phase 1 --seed 202612020000 --until-epoch EPOCH --output evidence/stress
```

Replace `EPOCH` with the desired numeric timestamp. The runner stops starting new cases at that boundary and finishes the current bounded case. A past boundary records zero executed cases; it is not evidence of regression coverage. SIGINT/SIGTERM requests a stop after the current case.

Each deterministic seed selects fresh source profiles, frame counts and durations, names including spaces and Unicode, nested folders, source containers, audio sample rates/channels, and editable destination presets. Every media command uses at most two codec threads and one filter thread. Cases run serially. The runner never edits app code or canonical `fixtures/campaign` media.

| Phase | Additional coverage |
| --- | --- |
| 1 | Folder import, editable presets, batch conversion, original byte/mtime preservation, independently decoded geometry/CFR/audio/captions, unchanged file bytes, compatible encoded packet preservation, and project reopen |
| 2 | Variable presentation timestamps, non-square pixels, known wrong rotation metadata, source clipping acceptance, explicit caption offset/trim, selected crop, and cancel/retry at real FFmpeg progress preserving completed media, captions and receipts |
| 3 | Real process-group SIGKILL and resume, fresh postflight, manifest and ZIP hashes, rejection of intentionally changed committed media/captions, and actual decoded colored panels at authored caption times |

Source generation and output verification are separate operations. The output verifier runs fresh ffprobe and FFmpeg commands, checks every decoded frame's dimensions and timing, measures decoded audio samples, parses delivered SRT independently, compares claimed copied packets, and checks MP4 branding. Phase 3 samples generated output pixels at the supplied timing anchors, so matching SRT timestamps alone cannot establish the synthetic event check. This oracle applies only to the runner's authored panels.

Cancellation is requested synchronously from the real encoder's first progress
callback. A short encode may already have ended when that callback is consumed;
this case proves cancellation before commitment and safe retry. The separate
long native UI test proves cancellation of an active media child. Earlier runner
snapshots polled the process table and could miss a short encode on a busy host;
the retained seed 202612022508 records that observation failure and its repaired
replays separately.

Each run saves `receipts.jsonl` and `summary.json` in its own `run-*` directory. Receipts retain exact seeds, profiles, tool versions, source code hashes, aggregate output observations, control-test evidence, resource measurements and failures. `tested-sources` stores one deduplicated source snapshot per tested core/runner hash, preserving the reconstruction code after later edits without retaining every generated media folder. The summary contains the next seed, snapshot paths and coverage counts. It distinguishes Python parent RSS, historical child maximum RSS, file descriptors, threads, and temporary workspace size. These observations help detect leaks; a stable sample is not a universal memory-safety proof.

Passing workspaces are removed only after sessions close and task-owned child processes finish. The first unexpected failing case is retained at `first-failure`, including generated sources, captions, project state, exact profile/seed, failure receipt and tested source snapshots. Later failures are retained separately as `failure-SEED-RUN_ID`; an existing first case never causes a new failure's media to be discarded. These folders are reproduction deliverables. Historical failure receipts remain failures after repair; a passing replay is recorded separately. Earlier runner snapshots used a first-case-only retention policy, which their receipts identify explicitly.

The default stops at the first unexpected failure and exits 1. `--keep-going` continues new seeds but still exits 1 when any case fails. A deliberately injected post-export mutation counts as a successful test only when fresh verification and ZIP creation reject it; the receipt names that injection explicitly. Do not exclude unexpected failures from a reported denominator.

If `core.py` or this runner changes, it stops before the next case and exits 75. Restart using the saved `next_seed` to test the new loaded code. This prevents a long-running interpreter from being presented as evidence for a later source edit. A normal case/deadline limit exits 0 only when no unexpected failures occurred. Report actual executed cases, tool/source versions and elapsed wall time separately from elapsed time in other concurrent work.

Replay the same generated input profile against the current app:

```sh
python3 scripts/stress_queue.py --phase PHASE --seed FAILED_SEED --cases 1 --output evidence/stress-recheck
```

Use the phase and seed in the failure receipt. The tested source snapshots identify the earlier implementation; a replay against changed code is a repair verification, not a claim that the earlier build passed.
