# Magic Encoder by Magic Hour

A free, open-source desktop app for local batch conversion and checked delivery.

Import a folder, choose delivery presets and a destination, review the proposed fixes, then run the queue. Magic Encoder inspects the source files and the actual exported files. The delivery folder includes the media, SRT captions and a manifest with hashes, measured properties and retained warnings.

No account, uploads, telemetry, updater, web server or required paid component. The application does not make internet requests. Bundled FFmpeg accepts only local `file` and `pipe` protocols.

## Download and run

[Download v0.1.0 for Ubuntu 24.04 ARM64](https://github.com/magichourhq/magic-encoder/releases/download/v0.1.0/magic-encoder-0.1.0-linux-aarch64.tar.gz) · [All release assets](https://github.com/magichourhq/magic-encoder/releases/tag/v0.1.0)

The tested binary target is **Ubuntu 24.04 ARM64 (`aarch64`) with X11 or XWayland**. Windows, macOS, x86-64 and native Wayland builds have not been verified. This is an early, focused desktop release. Encoding runs on your computer; no hosted encoding service is required.

After downloading the archive:

```sh
printf '%s  %s\n' dae0fa4c2bf4df8861aab9a527400aeb332cdfb149ffa5dee87495bcc2a296a6 magic-encoder-0.1.0-linux-aarch64.tar.gz | sha256sum -c -
tar -xzf magic-encoder-0.1.0-linux-aarch64.tar.gz
cd magic-encoder-0.1.0-linux-aarch64
sha256sum --status -c SHA256SUMS
./MagicEncoder
```

Keep the extracted folder together. The app has no Python, compiler, account or internet requirement. [Exact installation and first campaign instructions](docs/INSTALL.md) cover the GUI and CLI.

## Source, tests and evidence

This repository contains the application, regression suite, authored fixtures and build recipes. The portable release additionally contains the pinned third-party corresponding-source files, retained Ubuntu packages, component notices and curated native-demo/verification evidence. Download that kit and follow [REBUILD.md](docs/REBUILD.md) for the complete source build and regression setup. A bare Git clone does not contain `vendor/debs`, extracted `vendor/runtime-libs` or `vendor/sources`; prepare these as documented before running all tests. Do not skip the package-integrity tests to conceal missing build inputs.

The application, scripts, tests and fixtures match the verified implementation from local source commit `038e814`. The 323-test suite passed in both the main and fresh retained-source build runs, with the existing development dependencies reused in the latter. Clean offline runtime installation and both interruption-recovery lanes passed. The final varied run retained 624 passes and one interruption-observer failure; its diagnosis and successful replays remain in the evidence. No all-green randomized or fresh-machine source-dependency installation claim is made.

[Release verification summary](RELEASE-VERIFICATION.json) identifies the exact immutable package and the checks. Historical relative `evidence/` links in engineering notes refer to the downloadable kit's `source/evidence/` snapshot; full later acceptance receipts are summarized in the release verification file. Historical host paths in the kit are provenance, not paths you need to create. The source fixtures and media use authored shapes, timing anchors and synthesized audio.

## One focused delivery workflow

The included campaign prepares six four-second vertical clips for two internal delivery contracts:

| Destination | Geometry | Frame timing | Media |
| --- | --- | --- | --- |
| Instagram Reels campaign | 1080 × 1920 | CFR30 | H.264/yuv420p MP4, AAC stereo48kHz |
| LinkedIn video ad campaign | 1080 × 1350 | CFR25 | Same |

The default audio target is 192 kb/s, with a decoded sample-peak ceiling of -1 dBFS. Matching plain UTF-8 SRT captions are required. These are editable internal contracts, pinned against documented platform requirements. They do not certify advertising approval or an upload. [The specification](docs/delivery-spec.md) separates platform bounds from our choices and documents the published LinkedIn frame-rate conflict.

The [CC0 fixture folder](fixtures/README.md) contains wrong dimensions, real variable frame timestamps, erroneous rotation metadata, clipped audio, caption drift and a conforming source. The generator uses only authored shapes and synthesized tones. Its timing reference is explicit, so a caption timestamp check is never presented as general semantic understanding.

From a [prepared source checkout](docs/REBUILD.md), preview what needs to
change with `preflight`. Its JSON separates sources that
already match from sources ready for approval of proposed fixes. It exits 2 for
any mismatch or blocker and retains warnings and caption-sync status. See the
[read-only preflight command](docs/preflight-cli.md) for internal CI use.

```bash
.venv/bin/python -m magic_encoder preflight --source fixtures/campaign --preset reels --preset linkedin
```

An exit status of 2 is expected for these fixtures. Review the preflight report,
then run the campaign after confirming the fixture adjustments.

```bash
.venv/bin/python -m magic_encoder inspect fixtures/campaign --json
.venv/bin/python -m magic_encoder export \
  --source fixtures/campaign --project /tmp/magic-encoder-campaign \
  --preset reels --preset linkedin \
  --adjustments fixtures/approved-adjustments.json --approve-fixes
.venv/bin/python -m magic_encoder verify --project /tmp/magic-encoder-campaign
.venv/bin/python -m magic_encoder package --project /tmp/magic-encoder-campaign
```

Use a new project path for a fresh campaign. The included fixtures are already generated; rebuilding them is a separate development step in [REBUILD.md](docs/REBUILD.md). `--approve-fixes` records acceptance of the selected transformations and listed warnings. The fixture adjustment file explicitly selects the known orientation, caption offset/trim, approved timing anchors and retained clipping warning. Do not apply its content-specific fixes to unrelated media.

## What gets checked

- Decoded frame geometry, sample aspect ratio, rotation, progressive format and actual timestamp cadence.
- Exact planned frame count and endpoints, selected streams, full strict audio/video decode, H.264/AAC configuration, audio samples and file-size bounds.
- UTF-8 SRT structure, cue order, overlap, timeline bounds and comparison with an explicitly supplied timing reference.
- Source and output SHA-256 hashes, unchanged-copy integrity and fresh delivery checks before ZIP creation.
- The complete delivery-folder inventory, including unlisted files, unsafe links, damaged receipts and preserved prior outputs.

Originals stay in place. A compatible media file is copied byte for byte. Compatible video or audio streams are copied through the conversion when possible. Transformations are explicit, including scale/pad versus crop, orientation, audio attenuation and caption timing changes.

If frame-rate conversion requires a short silence tail to cover the final video frame, its exact duration appears in the proposed fixes before approval. Internal audio gaps and missing tails beyond the accepted source tolerance remain blockers. Compatible copies and remuxes keep their original streams when they already meet the target timing allowance.

A matching declared AAC encoder priming block before zero is shown for approval when audio already needs encoding. Export keeps source timestamps and checks the delivered audio interval.

Each queue item has its own staging directory. The complete media/caption/check receipt becomes visible through one atomic directory rename. The SQLite queue retains exact presets, approvals and progress. Cancel/retry works per output, completed files are immutable, and interrupted pending work can resume from the local project. The project must be outside the source folder.

Use a preset card's menu to save an editable preset and select it in a later project. All 17 requirements round-trip through the local library or a portable Magic Encoder JSON file. Saved choices do not change queued jobs. See [local presets](docs/local-presets.md).

The delivery check reports current-output success separately from whole-folder readiness. Default ZIP creation requires a clean checked folder. The explicit **Create ZIP of current verified outputs only…** action preserves other files and records their exclusion in its manifest. ZIP members are checked against the actual archived bytes, and a new archive never replaces an occupied name. See [checked delivery folders](docs/checked-delivery.md).

Lowering a clipped source's volume cannot restore lost audio detail. Its source-quality warning remains in the manifest. Without a timing reference or operator review, semantic caption sync stays unverified. The app checks a bounded campaign workflow rather than promising every codec or arbitrary damaged input.

## Tests and evidence

```bash
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q
```

The suite uses real FFmpeg processes and independently probes exported frames, cadence, geometry, audio and captions. It also checks actual upright pixels, corrupt packets, unsafe paths, immutable originals, unchanged copies, live cancellation, interruption/resume, output tampering and the bytes in delivery ZIPs. Qt integration tests run actual native widgets and worker exports.

Build timing and verification receipts are retained in the downloadable release evidence. `evidence/build-clock.json` records the real start and earliest 12-hour finish. A completed timed run requires the elapsed-time receipt and final checks; initial implementation or parallel agent time is not twelve elapsed hours.

The portable archive's curated evidence is a build-time snapshot. The release verification summary identifies the unchanged tested runtime archive and final exported package.

Adobe's [documented queue/preset workflow](docs/reference-protocol.md) guides the familiar interface. The user waived native Adobe access. No hands-on AME benchmark, Adobe project-file support or AME preset import is claimed. Shutter Encoder is the open-source baseline; native measurements are recorded separately from documentation.

## License and distribution

Application source: [GPL-3.0-or-later](LICENSE). Synthetic fixture media: [CC0](fixtures/LICENSE). No Adobe or Shutter source, artwork or proprietary component is copied into this application.

The offline distribution includes exact corresponding source materials, build recipes and notices for its GPL/LGPL components. See [NOTICE](NOTICE.md), [the component inventory](licenses/README.md) and hash-pinned source provenance. FFmpeg is compiled with the public GPL x264 implementation and built-in AAC, without a nonfree component. This is a copyright/distribution-rights record, not a blanket codec patent-clearance claim.
