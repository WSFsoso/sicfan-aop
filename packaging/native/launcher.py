"""PyInstaller entry point for the native SicFAN executable."""

from __future__ import annotations

import sys


def run() -> int:
    # Imported lazily so the launcher can import before the working directory
    # and environment file are prepared by hub.native.main().
    from hub.native import main

    return main()


if __name__ == "__main__":
    sys.exit(run())
