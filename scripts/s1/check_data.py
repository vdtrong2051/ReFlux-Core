"""A1 tracked data receipts; byte hashes must not be altered by A2."""

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def main():
    manifest = json.loads(
        (ROOT / "docs/development/S1/DATA_MANIFEST.json").read_text(encoding="utf-8-sig")
    )
    rows = manifest["tracked_files"]
    if len(rows) != 188:
        raise RuntimeError("Unexpected A1 data inventory")
    for row in rows:
        p = ROOT / row["path"]
        if (
            not p.is_file()
            or not p.resolve().is_relative_to(ROOT)
            or hashlib.sha256(p.read_bytes()).hexdigest() != row["sha256"]
        ):
            raise RuntimeError("Protected data mismatch: " + row["path"])
    print(f"PASS {len(rows)} A1 data hashes")


if __name__ == "__main__":
    main()
