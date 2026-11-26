"""Run from the source tree with the same interpreter used to launch the app."""
import sys
import unittest
import shutil
import subprocess
from pathlib import Path

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / "src"), str(root / "vendor")]
suite = unittest.defaultTestLoader.discover(str(root / "tests"))
result = unittest.TextTestRunner(verbosity=2).run(suite)
ui_ok = True
if shutil.which("node"):
    ui_ok = subprocess.run(["node", str(root / "tests/test_ui.mjs")]).returncode == 0
else:
    print("Node.js unavailable: UI state checks skipped")
raise SystemExit(not (result.wasSuccessful() and ui_ok))
