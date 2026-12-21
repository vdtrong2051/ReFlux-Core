import argparse
import hashlib
import os
import sys
import zipfile
from pathlib import Path

ROOT = Path(os.environ.get("REFLUX_SETUP_ROOT", str(Path(__file__).resolve().parents[4] / "_setup_ReFlux")))
EXPORT_DIR = ROOT / "Evidence" / "Exports"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


parser = argparse.ArgumentParser()
parser.add_argument("--task", required=True)
parser.add_argument("--source", required=True)
args = parser.parse_args()

source = Path(args.source).resolve()
if not source.is_dir():
    raise SystemExit("source is not a directory")
EXPORT_DIR.mkdir(parents=True, exist_ok=True)
zip_path = EXPORT_DIR / f"{args.task}_Evidence.zip"
checksum_path = EXPORT_DIR / f"{args.task}_Evidence.zip.sha256"

with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as z:
    for path in sorted(source.rglob("*")):
        if path.is_file():
            z.write(path, path.relative_to(source).as_posix())
with zipfile.ZipFile(zip_path, "r") as z:
    if z.testzip() is not None:
        raise SystemExit("ZIP CRC verification failed")

digest = sha256(zip_path)
checksum_path.write_text(f"{digest}  {zip_path.name}\n", encoding="ascii")
print(str(zip_path))
print(str(checksum_path))
