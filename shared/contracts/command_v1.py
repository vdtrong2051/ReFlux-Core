"""Version 1 local command contract; D2 additive capability extension."""
import hashlib
import json
import re
import time

MAX_BYTES = 8192
MAX_TTL_MS = 10000
IDENTITY = ('session_id', 'map_id', 'map_revision', 'map_hash', 'geometry_hash', 'run_id')
FIELDS = {'schema_version', 'command_id', 'issuer_id', 'target_id', 'command_type', 'issued_ms', 'ttl_ms', 'payload', *IDENTITY}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def now_ms():
    return time.time_ns() // 1_000_000


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False).encode('ascii')


def decode(raw):
    require(len(raw) <= MAX_BYTES, 'MESSAGE_TOO_LARGE')
    def pairs(items):
        result = {}
        for k, v in items:
            require(k not in result, 'DUPLICATE_FIELD')
            result[k] = v
        return result
    def bad(_):
        raise ValueError('NONFINITE_NUMBER')
    return json.loads(raw, object_pairs_hook=pairs, parse_constant=bad)


def identifier(value):
    return isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}', value) is not None


def validate(command):
    require(isinstance(command, dict) and set(command) == FIELDS, 'INVALID_FIELDS')
    require(type(command['schema_version']) is int and command['schema_version'] == 1, 'INVALID_VERSION')
    for key in ('command_id', 'issuer_id', 'target_id', 'command_type', 'session_id', 'map_id', 'map_revision', 'run_id'):
        require(identifier(command[key]), 'INVALID_' + key.upper())
    for key in ('map_hash', 'geometry_hash'):
        require(isinstance(command[key], str) and re.fullmatch(r'[a-f0-9]{64}', command[key]) is not None, 'INVALID_' + key.upper())
    require(type(command['issued_ms']) is int and 0 < command['issued_ms'] < 10**16, 'INVALID_ISSUED_MS')
    require(type(command['ttl_ms']) is int and 1 <= command['ttl_ms'] <= MAX_TTL_MS, 'INVALID_TTL')
    require(isinstance(command['payload'], dict) and len(encode(command)) <= MAX_BYTES - 512, 'INVALID_PAYLOAD')
    return command


def digest(command):
    return hashlib.sha256(encode(command)).hexdigest()


def result(command, status, code, **detail):
    return {'kind': 'result', 'command_id': command['command_id'], 'digest': digest(command), 'status': status, 'code': code, 'detail': detail}


def validate_result(command, row):
    require(isinstance(row, dict) and set(row) == {'kind', 'command_id', 'digest', 'status', 'code', 'detail'}, 'INVALID_RESULT')
    require(row['kind'] == 'result' and row['command_id'] == command['command_id'] and row['digest'] == digest(command), 'RESULT_IDENTITY_MISMATCH')
    require(row['status'] in ('APPLIED', 'REJECTED', 'BUSY') and identifier(row['code']) and isinstance(row['detail'], dict), 'INVALID_RESULT_STATE')
    if row['status'] == 'APPLIED':
        detail=row['detail']
        require(type(detail.get('tick')) is int and detail['tick']>=0,'INVALID_RESULT_TICK')
        if command['command_type']=='PROBE':
            require(row['code']=='PROBE_APPLIED' and detail.get('traffic_mutated') is False,'INVALID_PROBE_RESULT')
        else:
            from .control_v1 import COMMANDS
            require(command['command_type'] in COMMANDS and row['code']=='D2_APPLIED' and detail.get('action')==command['command_type'] and type(detail.get('traffic_mutated')) is bool and isinstance(detail.get('readback'),dict),'INVALID_D2_RESULT')
            require(command['command_type']!='INSPECT_TARGET' or detail['traffic_mutated'] is False,'INVALID_INSPECTION_RESULT')
        require(all(row['detail'].get(k) == command[k] for k in IDENTITY), 'RESULT_CONTEXT_MISMATCH')
    return row
