"""PyInstaller entry point. The app and CLI use the identical main function."""
import os
from pathlib import Path
import sys

# Keep font discovery local and independent of host fontconfig installation.
# A user-supplied fontconfig configuration retains precedence.
if getattr(sys, "frozen", False):
    config = Path(sys._MEIPASS) / "fonts" / "fonts.conf"
    if config.exists():
        os.environ.setdefault("FONTCONFIG_FILE", str(config))

from magic_encoder.__main__ import main

if __name__ == '__main__':
    raise SystemExit(main())
