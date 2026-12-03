# Distribution rights and provenance plan

Prepared 2026-12-02. This plan separates verified copyright licenses from unverified patent clearance. Nothing is published or sold in this task.

## Chosen implementation route

Magic Encoder is original local application code. License the source under GPL-3.0-or-later and include its full source, build/install scripts and license with the delivered package. Invoke FFmpeg and ffprobe as named external processes. Keep their notices and source provenance visible. Do not copy Shutter Encoder implementation, Adobe assets, Adobe project readers or AME preset parsers. The normal source/preset/destination/queue pattern is being implemented independently.

The inspected host tools were Ubuntu ARM64 **FFmpeg/ffprobe 6.1.1-3ubuntu5**, built with `--enable-gpl` and `--enable-libx264`. `ffmpeg -L` identified GPLv2-or-later without `--enable-nonfree`. The implementation instead selected a separately built **FFmpeg 8.0.1 plus x264**, with GPL/version3 enabled, network/device input and autodetection disabled, and exactly the local file/pipe protocols. The host FFmpeg is not redistributed. This selected build is not LGPL-only. Exact executable hashes, version/configuration output and build commands are retained in `evidence/media-build/`; exact source archives and licenses are inventoried in `licenses/` and shipped by the portable package recipe.

The [FFmpeg project's official legal page](https://ffmpeg.org/legal.html), retrieved 2026-12-02, states that optional GPL components change the applicable FFmpeg license, identifies libx264 as GPL, and requires corresponding source matching distributed binaries. When bundling the distro build, preserve the exact Ubuntu source package and packaging patches/build instructions, plus licenses and source for relevant non-system components. A link to latest upstream FFmpeg is not an exact corresponding-source substitute. Do not include a nonfree configuration. The packaging audit must decide whether these concrete obligations are actually met before labeling binary redistribution verified.

Use the free Qt for Python/PySide6 route for the native UI, with dynamically loaded unmodified libraries and no restriction on replacement or reverse engineering. The [official Qt for Python licensing page](https://doc.qt.io/qtforpython-6/licenses.html), accessed 2026-12-02, is the source for auditing the exact PySide6/Shiboken/Qt modules distributed. The wheel's actual license files, module inventory and exact source availability must be retained; the name PySide6 alone does not establish compliance for every bundled Qt module. Avoid optional paid modules and static bundling. Python's own notices accompany any redistributed runtime. No account or paid component is required.

## Media, fixtures and fonts

Fixtures are created from mathematical color panels, generated tones and original text. Keep their reproducible generator and explicit rights grant beside them. They must contain no customer media, production logs, stock footage, music, likeness, Adobe sample or downloaded platform content. If the generator renders a system font, either package the font's actual license and source/provenance or avoid redistributing font bytes. Embedding a rendered glyph into synthetic fixture pixels is different from bundling the font file. Use an explicitly licensed fixture grant, such as CC0, only for original material the project can dedicate.

Screenshots and recordings document the local software's behavior. Reference software is identified factually, without copying its assets into Magic Encoder or implying endorsement. The source project includes the actual Magic Hour name requested by the user; that does not create third-party trademark permission.

## Patent and commercial boundary

GPL rights establish copyright permission under stated conditions. They do not establish a worldwide H.264/AAC patent license. FFmpeg's own [patent discussion](https://ffmpeg.org/legal.html) says the applicability depends on jurisdiction and use. No blanket statement that H.264/AAC is patent-free, royalty-free everywhere, or commercially cleared is justified here. The deliverable can truthfully say its selected software components have audited open-source copyright terms; any public commercial distribution needs a separate codec-patent assessment for its jurisdictions and usage. No paid licensing purchase or publication is authorized in this task.

## Delivery evidence required

- Original source license and notices, dependency versions, hashes, exact bundled files and the offline installer.
- FFmpeg configuration/license receipt and either an explicit external-tool prerequisite or complete corresponding-source path for every bundled tool.
- PySide6/Shiboken/Qt/Python license inventory for the modules actually included, source availability and library replacement instructions.
- Fixture generator, fixture rights grant, media hashes and no external-media dependency.
- Clear statement of tested OS/architecture, no supported Adobe project/preset claim, and no platform-upload certification claim.

This document records the pre-build rights plan and the selected implementation route. The provisional portable package has a component inventory, source archives and successful offline-install receipts; see `docs/offline-package-plan.md`, `NOTICE.md` and `evidence/packaging/`. Final phase 2/3 changes still require rebuilding and checking the final package. Actual packaged inventory and source completeness determine that final verified status; source browsing alone is insufficient. The isolated Shutter/Java/reference FFmpeg runtime is for local comparison only and is excluded from Magic Encoder's shipping runtime.
