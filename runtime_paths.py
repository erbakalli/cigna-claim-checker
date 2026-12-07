"""Keep packaged application state outside PyInstaller's temporary directory."""
import os
import sys
from pathlib import Path


def local_root():
    if getattr(sys, "frozen", False):
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        return base / "Cigna Claim Checker"
    return Path(__file__).resolve().parent / ".local"


LOCAL_ROOT = local_root()
