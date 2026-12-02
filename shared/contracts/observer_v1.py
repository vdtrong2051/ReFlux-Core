"""Local observation only. No command protocol; no cross-app runtime imports."""
import hashlib
import json
import math

MAX_BYTES = 8 * 1024 * 1024
MAX_VEHICLES = 10000
# A new run must deliver its first advanced snapshot within the existing offline budget.
# This is NOT the running/paused freshness threshold (1 second).
STARTUP_TIMEOUT_S = 3.0


def encode(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def encode_wire(data):
    """Transport JSON: no canonical sorting; digest() remains unchanged."""
    return json.dumps(data, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


def digest(data):
    return hashlib.sha256(encode(data).encode('utf-8')).hexdigest()


def decode(raw):
    if not isinstance(raw, (str, bytes)) or len(raw.encode('utf-8') if isinstance(raw, str) else raw) > MAX_BYTES:
        raise ValueError('message too large')
    def pairs(items):
        d = dict(items)
        if len(d) != len(items):
            raise ValueError('duplicate key')
        return d
    def bad(_):
        raise ValueError('nonfinite JSON')
    return json.loads(raw, object_pairs_hook=pairs, parse_constant=bad)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def integer(x):
    return type(x) is int and x >= 0


def number(x):
    return type(x) in (int, float) and math.isfinite(x)


def identity(m):
    return (m['map_id'], m['map_revision'], m['map_hash'], m['geometry_hash'])
