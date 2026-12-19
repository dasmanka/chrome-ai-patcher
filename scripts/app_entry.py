"""Standalone desktop executable entry point for PyInstaller builds."""
from __future__ import annotations

import sys

from chrome_ai_patcher.cli import main

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
