"""Explicit engine paths and loopback config. No process launching or global env edits."""
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping
from .validation import decode, obj, version, text, require, integer

@dataclass(frozen=True,slots=True)
class EngineConfig:
    godot_console: str
    sumo_home: str
    python_version: str
    node_version: str
    host: str
    simulator_port: int
    command_center_port: int

    @classmethod
    def load(cls,path,env: Mapping[str,str]|None=None):
        d=obj(decode(Path(path).read_bytes()),("schema_version","godot_console","sumo_home","python_version","node_version","host","simulator_port","command_center_port"),"engine config")
        version(d.pop("schema_version")); env=env or {}
        for k,e in (("godot_console","REFLUX_GODOT_CONSOLE"),("sumo_home","SUMO_HOME")):
            require(isinstance(d[k],str),f"{k}: expected string")
            if not d[k]: d[k]=env.get(e,"")
            text(d[k],k)
            require(Path(d[k]).is_absolute(),f"{k}: absolute path required")
        for k in ("python_version","node_version"):text(d[k],k)
        require(d["host"]=="127.0.0.1","GD0 loopback only")
        for k in ("simulator_port","command_center_port"):
            require(1024<=integer(d[k],k)<=65535,"invalid unprivileged port")
        require(d["simulator_port"]!=d["command_center_port"],"ports must differ")
        return cls(**d)

    def engine_paths(self):
        godot=Path(self.godot_console); home=Path(self.sumo_home)
        require(godot.is_file(),"Godot executable missing")
        if godot.name.endswith("_console.exe"):
            require(godot.with_name(godot.name.removesuffix("_console.exe")+".exe").is_file(),"Godot paired executable missing")
        candidates=(home/"bin"/"sumo.exe",home/"bin"/"sumo")
        sumo=next((p for p in candidates if p.is_file()),None)
        require(sumo is not None and (home/"tools"/"traci"/"__init__.py").is_file(),"SUMO binary/tools missing")
        return {"godot":godot,"sumo":sumo,"sumo_tools":home/"tools"}
