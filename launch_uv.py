"""Top-level entry point for PyInstaller-packaged UltimateVision.exe."""

import multiprocessing
import sys


if __name__ == "__main__":
    multiprocessing.freeze_support()
    from velodesk.app import main

    main()
