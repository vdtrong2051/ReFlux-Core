import json
import math
import re

class ValidationError(ValueError):
    """Input is not valid under the specified contract."""

def require(condition, message):
    if not condition:
        raise ValidationError(message)

def obj(value, keys, name):
    require(isinstance(value, dict), f"{name}: expected object")
    require(set(value) == set(keys), f"{name}: missing/extra fields {set(value)^set(keys)}")
    return value

def array(value, name):
    require(isinstance(value, list), f"{name}: expected array")
    return value

def number(value, name):
    require(type(value) in (int, float), f"{name}: expected number")
    try:
        v = float(value)
    except OverflowError as e:
        raise ValidationError(f"{name}: out of range") from e
    require(math.isfinite(v), f"{name}: nonfinite")
    return v

def integer(value, name, minimum=0):
    require(type(value) is int and value >= minimum, f"{name}: invalid integer")
    return value

def text(value, name):
    require(isinstance(value, str) and bool(value.strip()), f"{name}: expected nonempty text")
    return value

def identifier(value, name):
    text(value, name)
    require(len(value)<=256 and re.fullmatch(r"[A-Za-z0-9_.:/#@+-]+", value) is not None, f"{name}: invalid ID")
    return value

def version(value):
    require(type(value) is int and value == 1, "Unsupported schema_version")

def decode(raw):
    def pairs(items):
        result={}
        for k,v in items:
            require(k not in result, f"Duplicate JSON key: {k}")
            result[k]=v
        return result
    def constant(value):
        raise ValidationError(f"Nonfinite JSON constant: {value}")
    try:
        return json.loads(raw, object_pairs_hook=pairs, parse_constant=constant)
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        raise ValidationError("Invalid JSON") from e

def encode(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
