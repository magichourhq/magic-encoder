# Magic Encoder delivery contract, version 1

Pinned before implementation on 2026-12-02 at 08:26 UTC (2026-12-02 00:26 America/Los_Angeles). This is one four-second vertical campaign packaged for two destinations: an Instagram Reels ad and a LinkedIn video ad. These exact values are Magic Encoder's internal delivery contract. Passing this contract does not promise platform acceptance, advertising approval, successful publishing, or a platform upload test. No upload is part of this project.

| Property | `reels` | `linkedin` |
| --- | --- | --- |
| Display size | 1080 × 1920, 9:16 | 1080 × 1350, 4:5 |
| Frame timing | Constant 30/1 fps | Constant 25/1 fps |
| Duration | 4.000 s, tolerance one output frame | 4.000 s, tolerance one output frame |
| Video | Exactly one H.264 stream, MP4, progressive, yuv420p, square pixels, no display rotation | Same |
| Audio | Exactly one AAC stereo stream, 48000 Hz, 192 kb/s nominal target (nominal minimum 128 kb/s) | Same |
| File size | At most 4000000000 bytes | 75000 to 500000000 bytes |
| Audio ceiling | Decoded sample peak no higher than -1.0 dBFS, allowing 0.1 dB measurement tolerance | Same |
| Captions | One plain UTF-8 SRT sidecar, exactly matching media basename; no embedded subtitle stream | Same |
| Extra streams | No additional audio, video, subtitle, data or attached-picture streams | Same |
| Geometry fix | Normalize rotation, scale to fit, pad black; never silently crop | Same |
| Source handling | Originals immutable; stream copy compatible streams; encode only when required | Same |

The batch contains six synthetic source clips and their SRT files. The defects are wrong dimensions, variable frame timing, incorrect display rotation, clipped audio, caption drift, and a compatible file that passes unchanged for Reels. The same pass file needs geometry and frame-rate conversion for LinkedIn. This makes stream-copy decisions destination-specific.

Sample-peak compliance is measured on decoded PCM. It is deliberately distinct from true peak and does not establish absence of historical clipping. A clipped source cannot be restored by reducing gain. Preserve a source-quality warning even after its exported sample peak meets the ceiling. Do not label a gain change as recovered lost audio detail.

The AAC bitrate is a requested nominal encoder target. The measured average can be much lower for simple tones, quiet audio or silence, even when the encoder was asked for 192 kb/s. The manifest records both requested target and observed average; a low average remains visible as a warning. Passing this internal contract does not certify an actual 128 kb/s minimum or resolve how a destination interprets its published bitrate guidance.

SRT checks reject invalid timestamps, negative timing, end before start, overlapping cues, and cues outside the checked output duration. General semantic caption synchronization cannot be inferred from arbitrary video plus SRT alone. The fixtures include an explicit timing oracle for known colored panels. Their audio is a continuous generated tone, not a synchronization anchor. Where the panel oracle is supplied, compare cue times within 80 ms. Without an oracle or human review, report semantic sync as unverified instead of pass. An offset fix must show its proposed change and require the operator's selection. Invalid out-of-bounds cues need a stated trim/remove/edit choice, not silent deletion.

Preflight blockers prevent a delivery from being marked ready: unreadable media, destination collision, missing required stream or sidecar, invalid captions, unsafe paths, and any contract mismatch with no selected valid fix. Fixable geometry/fps/audio mismatches remain visible with proposed transformations. Warnings preserve quality concerns such as upscaling, source clipping and unknown semantic caption sync. Postflight inspects the actual output, including decoded frame timing, display geometry, streams, audio samples and the delivered SRT. A successful FFmpeg exit is insufficient.

## Documented destination bounds and provenance

The [official Meta Ads Guide for Instagram Reels](https://business-auth.facebook.com/business/ads-guide/update/video/instagram-reels/outcome-engagement?locale=en_GB) was available through its current indexed primary-source text on 2026-12-02. Direct retrieval returned inaccessible. Its design advice specifies 9:16, MP4/MOV, H.264, square pixels, fixed frame rate, progressive scan and stereo AAC at 128 kb/s or more. It currently recommends 1440 × 2560. Its stated technical bounds include a four-GB maximum and a minimum width of 250 for ads shorter than 30 seconds. Our 1080 × 1920 target is a deliberate internal size, not the currently documented recommended resolution. The organic Instagram help page was inaccessible and is not a basis for further claims.

The [official LinkedIn Marketing Solutions specification](https://business.linkedin.com/advertise/ads/sponsored-content/video-ads/specs) allows 4:5 up to 1080 × 1350, three seconds to 30 minutes, MP4, AAC/MPEG4, sample rate below 64 kHz, and recommends 30 fps. The [official LinkedIn Help specification](https://www.linkedin.com/help/lms/answer/a424737/video-ads-advertising-specifications), retrieved in full on 2026-12-02, identifies H.264/VP8 and plain SRT captions, but says frame rate must be less than 30 fps. We resolve that published inconsistency conservatively with CFR25. Captions are optional on the destination, but mandatory in this internal campaign package. Peak ceiling, exact duration, stream count, sample format and no-rotation policy are also internal choices.

No upload, account, paid license, customer content, Adobe project import or Adobe preset compatibility is required or claimed. Requirements are stored in `fixtures/spec.json`. Future platform changes must create a new contract version instead of changing this benchmark silently.
