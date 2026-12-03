# Checked output timing and streams

Magic Encoder checks the actual exported media before committing a job. A
completed queue row records every decoded frame's geometry, pixel format and
sample aspect ratio, exact selected stream counts/configuration, decoded
sample peak, audio placement/coverage, captions and file-size bounds. The
selected video and audio also pass a complete strict FFmpeg decode to the null
muxer. No raw decoded audio or video is retained on disk.

Frame timing uses each integer decoded PTS and the selected stream's rational
time base. A compact interval of admissible constant periods tests every
picture against the preset's bounded rational frame rate. Its tolerance is
one actual timestamp tick, capped at one millisecond. Coarse clocks cannot
prove differences smaller than their recorded precision. A nearby measured
mean rate is not sufficient to pass.

The approved plan freezes an exact expected frame count and endpoints. Video
encoding follows the real `fps=eof_action=pass` policy: round the first PTS to
the nearest target picture, round the absolute source EOF upward, and count
between them. Copy/remux and audio-only encoding preserve the original decoded
video count and endpoints. This avoids the false extra picture from multiplying
a rounded decimal duration by frame rate, and detects a missing final picture
that still lies on a valid constant-rate grid.

An output needs at least two decoded pictures to measure its cadence. A source
containing one picture can still export when its target rate creates two or
more pictures. The source limit stays 600 seconds. Internal output inspection
allows the approved final-picture hold of less than one target period, while
still requiring the frozen exact count and endpoints; that extended output is
not accepted as a new source beyond the public source limit.

Audio/video start, coverage and timestamp discontinuity checks retain the
pinned contract's tolerance of one target video frame or two AAC packets plus
2 ms. Decoded PCM duration is checked against the independently decoded audio
frame timeline. This admits ordinary AAC priming and terminal rounding, and
rejects substantial offsets, interior gaps and truncated audio. The measured
peak is a decoded sample peak, not an inter-sample true-peak guarantee.

The exact final-duration observation belongs to the selected decoder. In the
retained +1 ms MP4 control, FFprobe 6 exposes its edit-list trim in the last
packet duration and FFmpeg 6 exports 100 pictures; FFprobe 8 exposes the complete
final decoded duration and FFmpeg 8 exports 101. Both match their recorded exact
endpoints. The +1 ms Matroska control exposes the same EOF and exports 101 on
both stacks. These observations do not claim universal edit-list equivalence
between decoder versions. Use the packaged tool versions for a repeatable
queue; a failed exact output check prevents commitment.

Plain UTF-8 SRT captions must remain in bounds, ordered, non-overlapping and
identical to the approved transformed cues at millisecond precision. Bounds
alone cannot establish semantic timing. A timing reference or explicit visual
review supplies that separate approval.

Changing the inspection policy invalidates pending approvals. Existing
completed payloads are preserved on reopen. A later explicit fresh check of a
legacy plan that never froze exact count/endpoints reports the missing proof;
it does not manufacture historical measurements.

The [timing verification receipt](../evidence/phase3-timing-implementation/verification.json)
links the actual current-source regressions, both tested FFmpeg versions, the
600-second terminal-hold export and historical negative controls. The prior
[every-frame SAR false pass](../evidence/phase3-timing-implementation/decoded-sar-before.json)
and [missing-final-picture false pass](../evidence/phase3-timing-implementation/missing-frame-valid-grid-before.xml)
remain unchanged evidence.
