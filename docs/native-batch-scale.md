# Native queue size and preview lifecycle

This check exercises the actual PySide6 `MainWindow`, import worker, source frame decoder and proposed-output frame decoder. It uses Qt's offscreen platform on Ubuntu 24.04 ARM64. It does not establish desktop compositor performance, throughput on other systems or support for additional media formats. The separate native XCB screenshots and export journey remain in [UI validation](ui-validation.md).

The fixture recipe makes four original synthetic solid-color MP4s with system FFmpeg 6, then copies them into 32 uniquely named sources with plain SRT sidecars. Both default campaign destinations produce 64 real queue rows. The canonical campaign fixtures are untouched. This is a queue and process lifecycle workload with deliberately simple content. It is not a diverse-footage or export-speed benchmark. The existing 32-source, 64-output [engine benchmark](queue-scaling-benchmark.md) supplies the independent output evidence; this check does not repeat that export.

The regression imports through the actual source line edit and Return action, observes the Qt event loop with a 10 ms timer, and samples the test process's RSS, descriptor count and descendants. It selects 12 rows and checks the actual decoded center pixel of both previews against the selected source color. It then switches rows 160 times, checks the final selected row and both decoded colors again, and closes while two real preview child PIDs have started. It verifies that all observed PID/start-time pairs have ended, no child remains, descriptors return to the prior count, and all 64 original media/sidecar hashes and modification times are unchanged. Source inspection never enables unapproved export.

The first run found a Qt lifecycle defect: rapid selection called `kill()` and `deleteLater()` before the old process finished. The controlled before regression failed with 91 `QProcess: Destroyed while process ... is still running` warnings. The initial exploratory run also recorded 15 warnings. Both runs selected the correct final colors and left no observed child after closing. These warnings establish premature object destruction, not a demonstrated corrupt output or a demonstrated persistent orphan.

The fix keeps retired preview processes alive until Qt reports that they stopped. A cancelled old process's error callback also checks the selected key and active process before changing a preview label. Window closing waits for active and retiring processes to finish before releasing their owner. The before source and receipts remain under `evidence/native-batch-scale/initial/` and `lifecycle-before/`. The exact first failed synthetic project is preserved in `lifecycle-before/failure-workspace.tar.gz`; the archive receipt verifies every member's hash and records removal of the now-redundant `/tmp` copy after checking owned process identities. `relocation-catalog.json` maps the old path to this archive. The before UI was captured before editing, and the before core copy matches the original receipt hash. `reconstructed-test-before.py` was reconstructed from the retained initial harness and exact recorded creation replacements. A pre-run hash of that test was not captured; this limitation is recorded explicitly.

The timer also exposed a final queue refresh pause of 1.27 to 1.62 seconds across three earlier runs. Profiling a real first 64-row refresh measured 1.247 seconds, including 1.237 seconds in row painting. Disabling table updates during batch population measured 0.033 seconds in a standalone experiment with that same project. The final implementation restores prior table update and signal states in `finally`. In the first complete final regression, the last refresh timer gap was about 112 ms; a separate 546 ms gap occurred during inspection on the busy shared host. These are observations, not a latency or speed guarantee.

The final 8 ms switching run and the existing real import/approval/export integration test passed together: **2 passed in 62.28 seconds**. Its 64-row import took 44.43 seconds; import timer p95 was 31.86 ms. There were no Qt warnings, all 13 source/proposed color checks matched, descriptors returned from 7 to 7, and no owned child remained. The process RSS rose from 84,176 to 94,044 KiB; this finite run does not prove long-term memory stability. A prior immediate-switch run of the process-lifecycle fix also passed with zero warnings. The final 25 ms switching profile also passed in a fresh process: 1 passed in 50.65 seconds, zero Qt warnings, all 13 color checks matched, descriptors 7 to 7, and no remaining owned child. Receipt hashes and exact input code versions are indexed in `evidence/native-batch-scale/index.json`.

![Actual native 64-row queue, selected source and proposed frame](../evidence/native-batch-scale/final-8ms/actual-64-row-native-window.png)

The screenshot is a direct capture of the real Qt window after the rapid switches. It was visually inspected. There is no recording claim for this offscreen check.

Run the regression from the repository root after following the source install instructions:

```bash
QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q tests/test_native_batch_scale.py
```

To retain a new receipt and actual window screenshot without overwriting prior evidence:

```bash
QT_QPA_PLATFORM=offscreen \
MAGIC_ENCODER_NATIVE_BATCH_EVIDENCE="$PWD/evidence/native-batch-scale/new-run" \
MAGIC_ENCODER_PREVIEW_SWITCH_MS=25 \
.venv/bin/python -m pytest -q -s tests/test_native_batch_scale.py
```

The switching interval accepts 0 through 30 ms and defaults to 8 ms. Passing synthetic temporary projects are removed after child shutdown. Failures retain their local project and exact generation commands. `evidence/native-batch-scale/index.json` links each retained receipt and its current hash. `refresh-profile.txt` and `refresh-batching-experiment.txt` retain the real profiling observations. No media or evidence was published.

After the lifecycle and painting repairs, the source and proposed preview commands were also given an explicit two-thread decoder budget and one filter thread before their inputs. The same larger native regression and existing export integration test passed together again:2 passed in30.52seconds. The new receipt is `evidence/native-batch-scale/bounded-preview-threads/receipt.json`; it records the resulting source hashes and zero Qt warnings. This timing is a fresh shared-host observation, not a cross-version speed comparison.
