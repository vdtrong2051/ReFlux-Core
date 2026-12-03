"""Functional L1 map: only sourced roads and actual SUMO signal link positions.
No fabricated buildings or physical asset positions. Detailed urban scene belongs to D1.
"""
from hashlib import sha256
from shared.foundation.validation import encode,require

def build_real_world(network,metadata):
    m=network.map;require((m.map_id,m.revision)==(metadata['map_id'],metadata['revision']),'real world identity mismatch')
    data=dict(schema_version=1,world_kind='real_l1',map_hash=m.content_hash(),geometry_hash=network.geometry_hash(),source_hash=metadata['files']['network.net.xml'],surfaces=[],objects=[],footprints=[],counts={},traffic_lights=[],bridge_edges=[],building_count=0)
    data['world_hash']=sha256(encode(data).encode('utf-8')).hexdigest();return data
