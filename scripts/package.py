"""Export only source and licenses; local documents/credentials are never included."""
import argparse
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FILES = [".gitignore", "pyproject.toml", "requirements.txt", "README.md", "UPSTREAM.md", "VALIDATION.md", "CHANGELOG.md",
         "LICENSE", "LICENSE.PDFMathTranslate-next", "run.py", "install.cmd", "启动.cmd"]
DIRECTORIES = ["src", "vendor", "tests", "scripts"]


def source_files():
    yield from (ROOT / name for name in FILES)
    for directory in DIRECTORIES:
        for path in sorted((ROOT / directory).rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts and not path.name.endswith((".pyc", ".pyo")) and not any(part.endswith(".egg-info") for part in path.parts):
                yield path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    files = list(source_files())
    args.destination.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(args.destination, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path in files:
            archive.write(path, "pdf2zh-lite/" + path.relative_to(ROOT).as_posix())
    print(f"Exported {len(files)} source files, {args.destination.stat().st_size:,} bytes")


if __name__ == "__main__":
    main()
