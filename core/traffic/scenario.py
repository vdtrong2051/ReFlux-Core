"""Resolve an explicit, local scenario. No arbitrary SUMO command-line injection."""

from dataclasses import dataclass
from pathlib import Path
from shared.foundation.validation import decode, obj, version, identifier, integer, require, text


@dataclass(frozen=True, slots=True)
class Scenario:
    map_id: str
    map_revision: str
    config_file: Path
    step_ms: int
    seed: int
    # C1: local allowlisted route profile; base map scenario identity stays immutable.
    demand_profile: str | None = None

    @classmethod
    def load(cls, path):
        p = Path(path).resolve()
        d = obj(
            decode(p.read_bytes()),
            ("schema_version", "map_id", "map_revision", "config_file", "step_ms", "seed"),
            "scenario",
        )
        version(d["schema_version"])
        identifier(d["map_id"], "map_id")
        identifier(d["map_revision"], "revision")
        name = text(d["config_file"], "config_file")
        rel = Path(name)
        require(
            not rel.is_absolute() and ".." not in rel.parts and rel.suffix == ".sumocfg",
            "invalid scenario config path",
        )
        config = (p.parent / rel).resolve()
        require(
            config.is_relative_to(p.parent) and config.is_file(),
            "scenario config missing/outside directory",
        )
        step = integer(d["step_ms"], "step_ms", 1)
        require(step <= 1000, "step exceeds supported range")
        seed = integer(d["seed"], "seed")
        require(seed <= 2147483647, "seed too large")
        return cls(d["map_id"], d["map_revision"], config, step, seed)
