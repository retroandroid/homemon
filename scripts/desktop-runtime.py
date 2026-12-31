"""Unpack the desktop's compressed libraries before PyInstaller loads them."""

import importlib
import sys
import tarfile
from pathlib import Path

bundle = Path(sys._MEIPASS)
compressed = bundle / "desktop-payload.tar.xz"
with tarfile.open(compressed, "r:xz") as payload:
    payload.extractall(bundle, filter="data")
try:
    compressed.unlink()
except PermissionError:
    # A Windows scanner may still have the file open. PyInstaller will
    # clean up the temporary directory when the process exits.
    pass
importlib.invalidate_caches()
