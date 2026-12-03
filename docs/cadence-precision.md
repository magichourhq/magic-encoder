# Fine-timebase cadence precision

A real source with sub-millisecond frame-timestamp variation was accepted as
constant frame rate and exported byte for byte. The output completed the app's
postflight even though its timestamps were not on the requested 30 fps grid.

This is an independent synthetic reproduction recorded in
`evidence/cadence-precision/receipt.json`. It preserves the failing source,
its SRT, the actual delivered output, queue database/manifest, generator recipe
and exact tested `core.py` snapshot. The receipt says whether that snapshot
still matched the active module immediately after the run. These three cases
use original generated patterns and sine waves under the adjacent CC0 notice.
No reference application or downloaded creative asset was used.

| Case | Actual timestamp unit | Actual decoded intervals | Grid error | App behavior before repair |
| --- | --- | --- | --- | --- |
| CFR MP4, 30 fps | 1/90000 s | Exactly 1/30 s | Zero | CFR, unchanged copy, complete |
| Alternating timestamp jitter MP4 | 1/90000 s | 32.888889, 33.766667 or 33.777778 ms | Up to 39 ticks, 0.433333 ms from the 30 fps origin grid | CFR, unchanged copy, complete |
| CFR Matroska, 30000/1001 fps | 1/1000 s | 33 or 34 ms | Up to 0.5 ms from the expected grid | CFR, video stream copy, complete; audio re-encoded |

The jitter fixture asks FFmpeg 6.1.1 to use a 90 kHz filter/encoder timebase,
with 40 extra ticks on odd frames. FFmpeg's floating-point `setpts` evaluation
and timestamp rounding result in an observed 39-tick positive residual for
odd frames and mostly a minus-one-tick residual for even frames. The receipt
retains every integer decoded timestamp, so the conclusion uses actual muxed
values rather than the filter expression's intended values.

The defective source's measured mean rate was 29.996723047 fps. The pre-repair
inspection compared successive frame intervals against their median with a
fixed 1 ms allowance. Its maximum interval deviation was 0.878 ms, so it was
marked constant. The difference from 30 fps was also below the separate
0.01 fps threshold. The real queue therefore chose `copy` and its postflight
repeated the same permissive check. Delivered and source SHA-256 hashes match.
Source media and captions retained their bytes and modification times.

A minimal repair should use integer frame timestamps and the selected stream's
rational `time_base`, rather than six-decimal printed timestamp strings. Test
every consecutive frame against the rational cadence required by the preset.
A valid quantized cadence may have floor/ceiling frame intervals; the phase
residuals across the complete timeline should remain within one timestamp
tick of a common phase. This accepts the real 1 ms Matroska quantization above
and rejects the 90 kHz MP4's 40-tick residual span. Derive source classification
from plausible rational advertised rates, but establish copy compatibility and
postflight acceptance against the actual requested preset rate. A mean rate
close to the target is insufficient proof of constant cadence.

A container cannot reveal timing differences smaller than its timestamp unit.
That is an evidence limit, not a reason to grant all fine-timebase files a
fixed 1 ms tolerance. Keep the timestamp unit and cadence evidence in the
inspection/manifest so an internal regression can distinguish the two cases.

Reproduce from the repository root using the existing local development
environment and installed independent FFmpeg:

```sh
nice -n 10 .venv/bin/python evidence/cadence-precision/recipe.py \
  --output evidence/cadence-precision-fresh-run
```

The retained `receipt.json` describes the original pre-repair run. A repair
must have its own fresh receipt, so the original failure remains inspectable.

## First repair and remaining checks

The first interval repair used the actual stream timestamp unit, bounded by
1 microsecond through 1 millisecond, instead of granting every stream 1 ms.
Its fresh replay is retained in `evidence/cadence-precision-repair`. It correctly
transcoded the jitter fixture to a perfect 30 fps timestamp grid. The output
has 121 frames because the existing disclosed EOF policy holds the final
picture for less than one frame to cover the complete 4.000144-second source.
The initial regression's 120-frame assumption was corrected to the ceiling
of source duration times output rate. That failed assertion did not establish
an application defect.

The same replay found a separate real problem: the valid quantized Matroska
video was stream copied into MP4 with a finer timestamp unit. Its inherited
33/34 ms timestamps were then judged against that finer unit, so postflight
failed. Preserve the source timing quantization during compatible remuxing,
or explicitly convert cadence if the target contract requires finer timing.
The completed control must establish actual video payload preservation as
well as correct timing, rather than accepting the failed queue row.

Before phase 3, exact target-grid enforcement was still pending. A separate
retained real before case, `evidence/cadence-precision-future-grid`, uses
perfect 29999/1000 fps video with a 1/29999-second timestamp unit. The required
preset is exactly 30 fps. The then-current mean-rate threshold copied the input
unchanged and completed postflight, delivering the actual 29999/1000 rate.
Its timestamps do not fit the 30 fps grid within one tick. The default full
regression suite includes a test requiring conversion to the exact target
rate; the timed phase-1/2 selection skips that phase-3 check.

The second repair preserved the source's 1/1000-second timestamp unit while
stream copying its compatible video into MP4. All three cases then completed.
`evidence/cadence-precision-repair-remux/receipt.json` retains the fresh replay,
whose exact core SHA-256 is
a89104a47cdf24bd0d825de1e55f4aac38d6bbd7f7798896b236a69712f02d30.
The targeted phase-1 tests passed: 3 passed and 1 phase-3 test skipped in 3.31 s.
They independently confirmed the jitter output's actual 30 fps grid, byte
preservation for exact CFR MP4, and matching encoded video packet hashes for
the quantized Matroska remux. Every source and SRT retained its bytes and
modification time.

An auxiliary checker in the early recipe inferred its expected rate from the
output extension, so it used 30 fps even for the NTSC preset's MP4 output.
That did not affect app behavior, the observed source failure, or the targeted
regression assertions. The original receipts remain unchanged; each evidence
directory now includes `independent-grid-by-preset.json`, which checks the
actual preset's rational rate. The recipe has been corrected for future runs.
The corrected fresh checks report phase spans of zero ticks for the exact
MP4 control and transcoded jitter, and 29/30 tick for the preserved Matroska
quantization. Phase 3 now implements exact target-grid checks, frozen integer-PTS frame counts and endpoints. See [checked output timing and streams](output-checks.md) for the current contract and fresh evidence.
