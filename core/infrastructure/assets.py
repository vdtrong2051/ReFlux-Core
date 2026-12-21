"""Canonical & portable asset registry resolver for OC-05 infrastructure and simulation entities."""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_REGISTRY_PATH = REPO_ROOT / "config/assets/asset_registry.json"


@dataclass(frozen=True, slots=True)
class AssetRef:
    asset_id: str
    category: str
    status: str  # AVAILABLE | PLACEHOLDER_REQUIRED | MISSING
    workspace: str | None
    relative_path: str | None
    web_url: str | None
    sha256: str | None
    license: str
    transform_metadata: dict[str, Any]
    representation_type: str = "model"
    texture_dependencies: list[str] | None = None
    pivot: str | None = None
    up_axis: str | None = None
    attachment: str = "ground"
    fallback_asset_id: str | None = None
    provenance: str = "UNSPECIFIED"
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
            "representation_type": self.representation_type,
            "texture_dependencies": list(self.texture_dependencies or []),
            "pivot": self.pivot,
            "up_axis": self.up_axis,
            "attachment": self.attachment,
            "fallback_asset_id": self.fallback_asset_id,
            "provenance": self.provenance,
            "notes": self.notes,
        }


class AssetResolver:
    """Portable path resolver mapping logical asset IDs to workspace-relative or configured roots.

    No hardcoded drive paths exist in runtime code: workspace roots default to siblings of
    ``REPO_ROOT`` and may be overridden via ``REFLUX_WORKSPACE_ROOT`` / ``REFLUX_SETUP_ROOT`` /
    ``REFLUX_REFERENCE_ROOT`` or constructor ``roots``.
    """

    def __init__(self, roots: dict[str, Path | str] | None = None) -> None:
        parent = REPO_ROOT.parent
        defaults: dict[str, Path] = {
            "ReFlux": Path(os.environ.get("REFLUX_WORKSPACE_ROOT") or REPO_ROOT),
            "_setup_ReFlux": Path(os.environ.get("REFLUX_SETUP_ROOT") or (parent / "_setup_ReFlux")),
            "_reference_ReFlux": Path(os.environ.get("REFLUX_REFERENCE_ROOT") or (parent / "_reference_ReFlux")),
        }
        if roots:
            for k, v in roots.items():
                defaults[k] = Path(v)
        self.roots = defaults

    def resolve_ref(self, ref: AssetRef, *, registry_key: str | None = None) -> dict[str, Any]:
        rel = ref.relative_path.replace("\\", "/") if ref.relative_path else None
        resolved_path: str | None = None
        exists = False
        effective_status = ref.status
        if ref.status == "AVAILABLE" and ref.workspace and rel:
            base = self.roots.get(ref.workspace)
            if base is not None:
                candidate = base / rel
                if candidate.is_file():
                    resolved_path = str(candidate)
                    exists = True
                else:
                    effective_status = "MISSING"
            else:
                effective_status = "MISSING"
        return {
            "registry_key": registry_key or ref.category,
            "logical_asset_id": ref.asset_id,
            "category": ref.category,
            "device_type": registry_key or ref.category,
            "representation_type": ref.representation_type,
            "status": effective_status,
            "declared_status": ref.status,
            "workspace": ref.workspace,
            "relative_path": rel,
            "web_url": ref.web_url,
            "resolved_path": resolved_path,
            "exists_on_disk": exists,
            "sha256": ref.sha256,
            "license": ref.license,
            "transform_metadata": dict(ref.transform_metadata),
            "texture_dependencies": list(ref.texture_dependencies or []),
            "pivot": ref.pivot,
            "up_axis": ref.up_axis,
            "attachment": ref.attachment,
            "fallback_asset_id": ref.fallback_asset_id,
            "provenance": ref.provenance,
        }


class AssetRegistry:
    """Read-only lookup mapping device types / logical IDs to audited 3D/visual assets or placeholders."""

    def __init__(self, entries: dict[str, AssetRef], source_path: str, resolver: AssetResolver | None = None) -> None:
        self._entries = dict(entries)
        self._by_id = {v.asset_id: v for v in entries.values()}
        self.source_path = source_path
        self.resolver = resolver or AssetResolver()

    @classmethod
    def load(cls, path: Path | str | None = None, *, resolver: AssetResolver | None = None) -> AssetRegistry:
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
                representation_type=row.get("representation_type", "model"),
                texture_dependencies=list(row.get("texture_dependencies", [])),
                pivot=row.get("pivot") or row.get("transform_metadata", {}).get("pivot"),
                up_axis=row.get("up_axis") or row.get("transform_metadata", {}).get("up_axis"),
                attachment=row.get("attachment", "ground"),
                fallback_asset_id=row.get("fallback_asset_id"),
                provenance=row.get("provenance", "CC0-1.0" if row.get("license") == "CC0-1.0" else "UNSPECIFIED"),
                notes=row.get("notes", ""),
            )
        return cls(entries, str(p), resolver=resolver)

    def resolve(self, key: str) -> AssetRef:
        if key in self._entries:
            return self._entries[key]
        if key in self._by_id:
            return self._by_id[key]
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

    def resolve_portable(self, key: str) -> dict[str, Any]:
        resolved_key = key if key in self._entries else None
        return self.resolver.resolve_ref(self.resolve(key), registry_key=resolved_key)

    def audit_all(self) -> list[dict[str, Any]]:
        return [self.resolver.resolve_ref(self._entries[k], registry_key=k) for k in sorted(self._entries)]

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
