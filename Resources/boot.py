"""Local, isolated entrypoint for the embedded interpreter."""

import runpy
import sys
from pathlib import Path

root = Path(__file__).resolve().parent
sys.path[:0] = [str(root / "Sources"), str(root / "packages")]
runpy.run_path(str(root / "Sources" / "bridge.py"), run_name="__main__")
