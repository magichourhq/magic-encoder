# Larger queue benchmark

On 2026-12-02, a real `EncoderSession` imported 32 local sources into 64 output jobs. Every job completed and passed a fresh application delivery check and an independent decoder check.

The sources are renamed repetitions of the six original CC0 campaign fixtures, with spaces, Unicode names and nested folders. Each source is four seconds long. The two small regression presets are 180×320 at 30 fps and 216×270 at 25 fps. This measures a larger queue and its checks. It does not establish production-footage throughput or compare encoding speed with another application.

| Stage | Measured wall seconds |
| --- | ---: |
| Generate six private template fixtures | 6.11 |
| Import, inspect and plan 32 sources | 21.83 |
| Explicit approval of 64 plans | 3.12 |
| Serial export, including checks before commit | 44.59 |
| Fresh application delivery checks for all 64 outputs | 19.63 |
| Independent decoded-output checks for all 64 outputs | 51.39 |

The method counts were 49 transcodes, 5 remuxes and 10 unchanged media copies. All 10 copies had exactly the same SHA256 as their source media. Compatible copied video and audio streams were also checked using encoded-packet SHA256 lists. The 64 original media and caption files retained both their SHA256 and modification time.

The independent checker used system FFmpeg/ffprobe 6.1.1, separately from bundled FFmpeg/ffprobe 8.0.1 used by the candidate engine. It checked every decoded video frame, geometry, pixel format, sample aspect ratio, frame count and cadence, timeline start and duration, stream types, audio channel count and sample rate, decoded sample peak and audio coverage, strict SRT structure and the fixture's three authored caption anchors. Semantic caption checks here depend on those explicit synthetic anchors.

The host was Linux aarch64 with 16 logical CPUs, running other workloads. This benchmark used nice level 10, two codec threads, one filter thread and one export at a time. The exact engine source tested was SHA256 `08cd9aff2825a7f9f1977a241b6d48ca3cc6d4b52e50d7ce8ba9d79fe5d7d7be`. Its source did not change during the run. These results apply to that snapshot, not to later edits without another run.

The complete receipt, per-output hashes and exact tested source snapshot are under [`evidence/queue-scaling/run-20261202T095351Z-3076684`](../evidence/queue-scaling/run-20261202T095351Z-3076684/receipt.json). The passing generated media workspace was removed after verifying that no owned FFmpeg/ffprobe process remained. Failing runs retain their private workspace for reproduction.

Reproduce from the repository, with local Python dependencies and the media tools available:

```bash
nice -n 10 .venv/bin/python scripts/benchmark_queue_scaling.py --sources 32
```

The driver freezes a new exact source snapshot for each run and writes a separate receipt. It supports 6 to 128 sources. System FFmpeg needs the lavfi generator used by the fixture script; the restricted portable runtime intentionally does not include that input device.

## 256-output first-phase run

The later run at 11:50–11:55 UTC imported 128 sources into 256 jobs. All 256 exports passed both fresh application checks and the independent checks described above. All 256 original media/caption files retained their hashes and modification times. There were 193 transcodes, 21 remuxes and 42 byte-for-byte media copies. The exact engine was `a89104a47cdf24bd0d825de1e55f4aac38d6bbd7f7798896b236a69712f02d30`, unchanged during the run.

| Stage | Measured wall seconds |
| --- | ---: |
| Generate six private template fixtures | 2.91 |
| Import, inspect and plan 128 sources | 26.78 |
| Explicit approval of 256 plans | 10.33 |
| Serial export, including checks before commit | 93.23 |
| Fresh application delivery checks for all 256 outputs | 45.95 |
| Independent decoded-output checks for all 256 outputs | 88.17 |

The [receipt and retained exact source](../evidence/queue-scaling-256/run-20261202T115036Z-3897074/receipt.json) include every output observation. The passing generated workspace was removed after its owned media processes exited. This was another busy-host observation with the same bounded media-thread settings, not a throughput guarantee.

```bash
nice -n 10 .venv/bin/python scripts/benchmark_queue_scaling.py --sources 128 --output evidence/queue-scaling-256
```

## Approval transaction verification in hours 4–8

The 12:42–12:53 UTC repeat used the same 128-source/256-output profile, presets and thread bounds. All 256 outputs passed fresh application checks and independent decoded-frame, audio, caption and copied-packet checks. The same 193 transcodes, 21 remuxes and 42 unchanged media copies completed, and all 256 original media/caption hashes and modification times were preserved. The tested core was `e1531bff0dc12f3d010ef1f7050507669bb324271e4115a90d5681b29f3aeb75`, unchanged during the run.

| Stage | Measured wall seconds |
| --- | ---: |
| Generate six private template fixtures | 10.28 |
| Import, inspect and plan 128 sources | 90.54 |
| Explicit approval of 256 plans | 0.104 |
| Serial export, including checks before commit | 192.25 |
| Fresh application delivery checks for all 256 outputs | 119.66 |
| Independent decoded-output checks for all 256 outputs | 202.34 |

The approval operation now updates all eligible job approvals and their individual event records in one SQLite transaction. The previous implementation committed each job and event separately. The measured approval stage decreased from 10.33 seconds to 0.104 seconds in these two runs. Other stages were slower in the later busy-host run; this is an observation about the approval change, not a claim of faster overall encoding or a controlled machine-performance comparison.

The [second-phase receipt](../evidence/queue-scaling-phase2-256/run-20261202T124253Z-77215/receipt.json) retains the exact source and every independently checked output. Its passing private workspace was removed after owned media children exited. A subsequent close/cancel synchronization correction is outside that tested snapshot and has separate regression evidence.
