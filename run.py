"""Run from source without installing this project's package."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "vendor")]

if __name__ == "__main__":
    from pdf2zh_lite.__main__ import main
    main()
