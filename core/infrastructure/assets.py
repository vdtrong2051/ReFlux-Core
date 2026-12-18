"""Canonical asset registry resolver for OC-05 infrastructure and simulation entities."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any

DEFAULT_REGISTRY_PATH = Path(__file__).resolve().parents[2] / "config/assets/asset_registry.json"


@dataclass(frozen=True, slots=True)
class AssetRef:
    asset_id: str
    category: str
    status: str  # AVAILABLE | PLACEHOLDER_REQUIRED
    workspace: str | None
    relative_path: str | None
    web_url: str | None
    sha256: str | None
    license: str
    transform_metadata: dict[str, Any]
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "asset_id": self.asset_id,
            "category": self.category,
            "status": self.status,
            "workspace": self.workspace,
            "relative_path": self.relative_path,
            "web_url": self.web_url,
            "sha256": self.sha256,
            "license": self.license,
            "transform_metadata": dict(self.transform_metadata),
            "notes": self.notes,
        }


class AssetRegistry:
    """Read-only lookup mapping device types to audited 3D/visual assets or placeholders."""

    def __init__(self, entries: dict[str, AssetRef], source_path: str) -> None:
        self._entries = dict(entries)
        self.source_path = source_path

    @classmethod
    def load(cls, path: Path | str | None = None) -> AssetRegistry:
        p = Path(path) if path is not None else DEFAULT_REGISTRY_PATH
        raw = json.loads(p.read_text(encoding="utf-8"))
        entries: dict[str, AssetRef] = {}
        for key, row in raw.get("assets", {}).items():
            entries[key] = AssetRef(
                asset_id=row["asset_id"],
                category=row["category"],
                status=row["status"],
                workspace=row.get("workspace"),
                relative_path=row.get("relative_path"),
                web_url=row.get("web_url"),
                sha256=row.get("sha256"),
                license=row.get("license", "UNKNOWN"),
                transform_metadata=dict(row.get("transform_metadata", {})),
                notes=row.get("notes", ""),
            )
        return cls(entries, str(p))

    def resolve(self, key: str) -> AssetRef:
        if key in self._entries:
            return self._entries[key]
        return AssetRef(
            asset_id=f"placeholder-{key.lower()}",
            category=key,
            status="PLACEHOLDER_REQUIRED",
            workspace=None,
            relative_path=None,
            web_url=None,
            sha256=None,
            license="N/A",
            transform_metadata={},
            notes="No registered asset entry",
        )

    def keys(self) -> list[str]:
        return sorted(self._entries)

    def summary(self) -> dict[str, Any]:
        avail = sum(1 for v in self._entries.values() if v.status == "AVAILABLE")
        placeholder = sum(1 for v in self._entries.values() if v.status != "AVAILABLE")
        return {
            "source_path": self.source_path,
            "total_entries": len(self._entries),
            "available": avail,
            "placeholder_required": placeholder,
        }
