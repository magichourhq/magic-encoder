# Third-party component records

Magic Encoder's original application code is GPL-3.0-or-later. Synthetic campaign fixtures are CC0-1.0; see their `LICENSE` and provenance.

The portable package carries its third-party copyright and license text in this directory. Exact upstream source archives are retained with SHA-256 in `source-provenance.json`. GPL/LGPL Ubuntu runtime source packages and their distribution patches are verified against official source-package `.dsc` SHA-256 records in `ubuntu-source-provenance.json`. Missing XCB runtime packages downloaded from Ubuntu's signed package indexes are recorded in `offline-deb-provenance.json`.

The final generated `bundle-components.json` maps shipped binaries to their origin and notices. It is authoritative for what is in a particular package. Pre-build host inventories are not package support or redistribution claims. Corresponding source accompanies the runnable archive locally; no future download, paid component or source request is required.

The FFmpeg build uses GPL-compatible x264, enables GPLv3 and disables network protocols. No nonfree component is included. `scripts/build_media_tools.py` records the complete configure command and compiler/build evidence. FFmpeg uses its native AAC implementation. Source-code copyright license compliance does not make a blanket codec patent-clearance claim for every jurisdiction or future use.

Qt/PySide/Shiboken community libraries use the LGPLv3 option; the archive retains Qt shared libraries and includes their source, license texts, third-party attributions and build information. The application source and scripts are included without restrictions on modified-library debugging or reverse engineering that the LGPL permits. The Qt project offers commercial licenses separately; they are not required for this GPL application and none was purchased.

CPython uses the PSF license and retained third-party notices. PyInstaller's generated bootloader uses its explicit bootloader exception; PyInstaller runtime hooks use Apache-2.0. GCC runtime libraries retain the GCC Runtime Library Exception. Other library notices are copied from the exact installed Ubuntu package's machine-readable copyright file, rather than inferred from a filename.

The separately copied `libgcc_s.so.1` and `libstdc++.so.6` also carry their exact Ubuntu `gcc-14` corresponding source and distribution patches. The exception permits eligible application combinations; it does not remove the source obligation when the runtime library itself is redistributed. Their source version and SHA-256 records are enforced alongside the other retained copyleft runtime sources. Qt/PySide attribution metadata is accompanied by every locally referenced `LicenseFile`, including files whose names do not begin with `LICENSE` or `COPYING`.
