"""Integer simulation time; wall clock metadata separate; no scheduler in C2."""
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import uuid4
from .validation import identifier, integer, require, text, obj, version

@dataclass(frozen=True,slots=True)
class SessionContext:
    run_id: str
    map_id: str
    map_revision: str
    tick: int
    step_ms: int

    def __post_init__(self):
        for k in ("run_id","map_id","map_revision"):identifier(getattr(self,k),k)
        integer(self.tick,"tick");integer(self.step_ms,"step_ms",1)

    @classmethod
    def new(cls,map_id,map_revision,step_ms=100):
        return cls(uuid4().hex,map_id,map_revision,0,step_ms)

    @property
    def simulation_ms(self): return self.tick*self.step_ms

    def at_tick(self,tick):
        integer(tick,"tick");require(tick>=self.tick,"Tick cannot go backwards in a run")
        return SessionContext(self.run_id,self.map_id,self.map_revision,tick,self.step_ms)

    def reset(self): return SessionContext.new(self.map_id,self.map_revision,self.step_ms)

def validate_envelope(d):
    d=obj(d,("schema_version","message_id","kind","sender","target","run_id","seq","simulation_ms","wall_utc","payload"),"envelope")
    version(d["schema_version"])
    for k in ("message_id","kind","sender","target","run_id"):identifier(d[k],k)
    integer(d["seq"],"seq");integer(d["simulation_ms"],"simulation_ms")
    wall=text(d["wall_utc"],"wall_utc")
    try: t=datetime.fromisoformat(wall.replace("Z","+00:00"))
    except ValueError as e: raise ValueError("Invalid wall_utc") from e
    require(t.tzinfo is not None and t.utcoffset()==timezone.utc.utcoffset(None),"wall_utc must be UTC")
    require(isinstance(d["payload"],dict),"payload must be object")
    from .validation import encode,decode
    # copy, disallow nonfinite values, no shared mutable source object
    return decode(encode(d))
