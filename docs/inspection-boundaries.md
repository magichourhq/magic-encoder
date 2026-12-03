# Inspection boundaries and fractional delivery

On 2026-12-02, ten separate real-media boundary cases produced nine expected observations and one failing fractional conversion. These checks used authored shapes and a generated sine tone, system FFmpeg/ffprobe 6.1.1 as generator and independent decoder, and bundled FFmpeg/ffprobe 8.0.1 as the candidate. The initial receipt, commands, source hashes and first failure are in [inspection-boundaries](../evidence/inspection-boundaries/receipt.json).

## Confirmed fractional conversion defect and repair

A 120-frame 30 fps input converted to a `30000/1001` preset was marked complete. The FPS filter formatted that rate as the decimal `29.97002997`. The exported MP4 consequently used rate `1997931998/66664331` and time base `1/1997931998`. The bundled FFmpeg 8 decoder read 120 orderly frames. Independent FFprobe 6 read 118 frames, starting at 0.033367 seconds, with gaps, repeated timestamps and a backward timestamp near the end. An FFmpeg 6 passthrough decode also produced 118 frames and reported nonmonotonic DTS. A successful candidate postflight had missed a real compatibility problem.

Changing only the filter expression to `fps=30000/1001` produced rate `30000/1001`, time base `1/30000`, and 120 frames from timestamp zero in both decoders. Every decoded interval was 0.033366 or 0.033367 seconds. The retained [alternative proof](../evidence/inspection-boundaries/fraction-repair-proof.json) records both decoders, every timestamp, exact command and media hashes. The original bad output, authored source and repaired output are retained under its workspace.

The parent engine now uses `Fraction(str(preset.fps)).limit_denominator(1_000_000)` when building the filter. A denominator bound of 1001 is the smallest that preserves these NTSC fractions; the chosen million also allows finer editable rates. With the validated maximum of 120 fps, that bounds the numerator to 120 million and avoids the nearly two-billion time scale observed here. This is a practical bound for the supported rates, not a claim that every possible arbitrary rational rate was tested.

[The targeted regression](../tests/test_fractional_delivery.py) passed two tests in 3.64 seconds. It performs three real conversions, to `30000/1001`, `24000/1001` and decimal `29.97`, then verifies exact stored rate, frame count, zero origin and all intervals independently in both decoders. Two unchanged NTSC controls verify byte-for-byte media and caption preservation. Original media/caption hashes and modification times are checked. The [result receipt](../evidence/inspection-boundaries/regression-after.json) records the core hash immediately after the run and the exact test/log hashes.

Run only this regression with:

```bash
nice -n 10 .venv/bin/python -m pytest -q tests/test_fractional_delivery.py
```

## Other bounded observations

- Audio-only MP4 imports as a blocked row with “No readable video stream.” Video-only MP4 imports as a blocked row with `audio_missing`. Neither can be approved or create an output.
- A literal source filename containing a colon, newline, Chinese characters, brackets, shell punctuation and uppercase `.MP4` imports and exports successfully. Source media/caption bytes remain unchanged.
- The original boundary run found that uppercase `.SRT` was missed on this case-sensitive filesystem. Source discovery now accepts case-insensitive SRT suffixes with the same basename, preserves original sidecar bytes, and blocks ambiguous duplicate suffix variants. `tests/test_caption_discovery.py` verifies actual import/export and resolution without losing other queue items; the earlier receipt remains a historical observation.
- An actual real-time-limited decoder invoked through `LocalTools.capture` exceeded a deliberately shortened 0.25-second deadline, failed in about 0.254 seconds, and left no matching decoder process. This proves the subprocess timeout/reaping path. It does not claim that the full 180-second inspection deadline was elapsed or that cancellation during every inspection stage was tested.

The proof script and media use only local synthetic inputs and no network. Passing temporary proof media remain held because two protected same-user process resources could not be read during the ownership scan. The cleanup receipt records that access limit and no deletion. The first failure and repair remain required evidence in all cases.
