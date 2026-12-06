"""Bounded static-map paging over existing v1 WebSockets.

The 8 MiB individual message limit stays unchanged. Only immutable map payloads
may use ordered pages; at most one 128 MiB transfer is assembled per connection.
Live frames and commands cannot use this extension.
"""
import base64
import hashlib
import json
import re
import time
import asyncio
from .observer_v1 import MAX_BYTES, encode_wire, decode, require

PAGE_BYTES = 1024 * 1024
MAX_TRANSFER_BYTES = 128 * 1024 * 1024
MAX_PAGES = MAX_TRANSFER_BYTES // PAGE_BYTES
KINDS = frozenset(('map', 'observer_map', 'gd2_scene'))
FIELDS = {'schema_version','kind','transfer_kind','transfer_id','index','count','total_bytes','payload'}


def validate_payload(data):
    size = len(encode_wire(data).encode('utf-8'))
    require(size <= MAX_BYTES or data.get('kind') in KINDS, 'only static maps may be paged')
    require(size <= MAX_TRANSFER_BYTES, 'static map transfer exceeds total bound')
    return size


def encode_messages(data):
    raw = encode_wire(data).encode('utf-8')
    require(len(raw) <= MAX_TRANSFER_BYTES, 'static map transfer exceeds total bound')
    if len(raw) <= MAX_BYTES:
        return (raw.decode('utf-8'),)
    require(data.get('kind') in KINDS, 'only static maps may be paged')
    fingerprint = hashlib.sha256(raw).hexdigest()
    count = (len(raw) + PAGE_BYTES - 1) // PAGE_BYTES
    return tuple(encode_wire(dict(schema_version=1, kind='map_page',
        transfer_kind=data['kind'], transfer_id=fingerprint, index=i, count=count,
        total_bytes=len(raw), payload=base64.b64encode(raw[i*PAGE_BYTES:(i+1)*PAGE_BYTES]).decode('ascii')))
        for i in range(count))


async def send_owner_payload(ws, data):
    """Window of one page protects Godot's unchanged 8 MiB inbound buffer."""
    messages=encode_messages(data)
    for raw in messages:
        await asyncio.wait_for(ws.send(raw),3)
        if len(messages)>1:
            page=decode(raw)
            ack=decode(await asyncio.wait_for(ws.recv(),10))
            require(isinstance(ack,dict) and set(ack)=={'schema_version','kind','transfer_id','index'} and
                    type(ack['schema_version']) is int and ack['schema_version']==1 and ack['kind']=='map_page_ack' and
                    ack['transfer_id']==page['transfer_id'] and type(ack['index']) is int and ack['index']==page['index'],
                    'invalid map page acknowledgement')


def _json(raw):
    def pairs(items):
        out = dict(items)
        require(len(out) == len(items), 'duplicate reassembled JSON key')
        return out
    def bad(_):
        raise ValueError('nonfinite reassembled JSON')
    return json.loads(raw, object_pairs_hook=pairs, parse_constant=bad)


class MapAssembler:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.reset()

    def reset(self):
        self.meta = None
        self.parts = []
        self.size = 0
        self.started = None

    def accept(self, raw):
        """Return a complete object or None; any invalid page clears partial state."""
        try:
            page = decode(raw)
            require(isinstance(page,dict), 'transfer object required')
            if page.get('kind') != 'map_page':
                require(self.meta is None, 'interleaved map transfer')
                return page
            require(set(page)==FIELDS and type(page['schema_version']) is int and page['schema_version']==1, 'map page fields')
            require(page['transfer_kind'] in KINDS and isinstance(page['transfer_id'],str) and re.fullmatch('[0-9a-f]{64}',page['transfer_id']), 'map page identity')
            require(all(type(page[k]) is int for k in ('index','count','total_bytes')), 'map page integers')
            require(0 <= page['index'] < page['count'] <= MAX_PAGES and
                    MAX_BYTES < page['total_bytes'] <= MAX_TRANSFER_BYTES and
                    page['count'] == (page['total_bytes']+PAGE_BYTES-1)//PAGE_BYTES, 'map page bounds')
            meta = tuple(page[k] for k in ('transfer_kind','transfer_id','count','total_bytes'))
            if self.meta is None:
                require(page['index']==0, 'map transfer must start at zero')
                self.meta = meta
                self.started = self.clock()
            require(meta==self.meta and page['index']==len(self.parts) and self.clock()-self.started<=30, 'map page sequence/timeout')
            require(isinstance(page['payload'],str) and len(page['payload']) <= 4*((PAGE_BYTES+2)//3), 'map page payload bound')
            chunk = base64.b64decode(page['payload'], validate=True)
            expected = PAGE_BYTES if page['index'] < page['count']-1 else page['total_bytes']-PAGE_BYTES*(page['count']-1)
            require(len(chunk)==expected, 'map page length')
            self.parts.append(chunk);self.size += len(chunk)
            if len(self.parts) < page['count']:
                return None
            payload = b''.join(self.parts)
            require(self.size==page['total_bytes'] and hashlib.sha256(payload).hexdigest()==page['transfer_id'], 'map transfer checksum')
            obj = _json(payload)
            require(isinstance(obj,dict) and obj.get('kind')==page['transfer_kind'], 'map transfer payload kind')
            self.reset()
            return obj
        except Exception:
            self.reset()
            raise
