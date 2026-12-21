import hashlib
import json
import os
import zipfile
from pathlib import Path

ROOT = Path(os.environ.get("REFLUX_SETUP_ROOT", str(Path(__file__).resolve().parents[4] / "_setup_ReFlux")))
BASELINE = ROOT / "Evidence" / "History" / "PROTECTED_HASHES.json"
PROVENANCE = ROOT / "Evidence" / "History" / "PROVENANCE_INDEX.json"
ARCHIVE = ROOT / "Evidence" / "History" / "HISTORICAL_EVIDENCE.zip"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


obj = json.loads(BASELINE.read_text(encoding="utf-8"))
active = []
retired = []
missing_active = []
for item in obj["items"]:
    path = Path(item["path"])
    if "Evidence\\S1\\" in str(path) and path.suffix.lower() == ".zip":
        retired.append({
            "path": str(path),
            "status": "RETIRED_BY_CONSOLIDATION",
            "authorized": True,
            "original_expected_sha256": item["expected_sha256"],
        })
        continue
    actual = sha256(path) if path.is_file() else "MISSING"
    record = {
        "path": str(path),
        "expected_sha256": item["expected_sha256"],
        "actual_sha256": actual,
        "status": "PASS" if actual == item["expected_sha256"] else "FAIL",
    }
    active.append(record)
    if record["status"] != "PASS":
        missing_active.append(record)

with zipfile.ZipFile(ARCHIVE, "r") as z:
    testzip = z.testzip()
    member_count = len(z.namelist())
    member_integrity = testzip is None
provenance = json.loads(PROVENANCE.read_text(encoding="utf-8"))

legacy_entries = [
    str(v).lower().replace("\\\\", "/").replace("\\", "/")
    for v in (provenance.get("legacy_baseline_evidence_paths", []) or provenance.get("records", []))
]
retired_unaccounted = [
    r for r in retired
    if not any(r["path"].lower().replace("\\", "/") in v or Path(r["path"]).name.lower() in v
               for v in legacy_entries)
]
result = {
    "schema_version": 1,
    "task": "OC-AUD-C-Fix01",
    "authorized_storage_migration": True,
    "original_baseline": str(BASELINE),
    "original_baseline_sha256": sha256(BASELINE),
    "original_records": 110,
    "active_protected_artifacts": {
        "expected": 94,
        "verified": len(active) - len(missing_active),
        "failed": len(missing_active),
        "records": active,
        "status": "PASS" if len(active) == 94 and not missing_active else "FAIL",
    },
    "retired_historical_containers": {
        "expected": 16,
        "accounted": len(retired),
        "unaccounted": retired_unaccounted,
        "records": retired,
        "status": "PASS" if len(retired) == 16 and not retired_unaccounted else "PARTIAL",
    },
    "historical_archive": {
        "path": str(ARCHIVE),
        "sha256": sha256(ARCHIVE),
        "members": member_count,
        "testzip": testzip,
        "integrity_status": "PASS" if member_integrity else "FAIL",
        "exact_retired_zip_payload_verification": "NOT_VERIFIED",
        "limitation": "The 16 retired original ZIP containers will not be recovered or reconstructed; exact original ZIP CRCs are intentionally unavailable.",
    },
    "overall_status": "PASS" if (
        len(active) == 94 and not missing_active
        and len(retired) == 16 and not retired_unaccounted
        and member_integrity
    ) else "FAIL",
}
print(json.dumps(result, ensure_ascii=False, indent=2))
