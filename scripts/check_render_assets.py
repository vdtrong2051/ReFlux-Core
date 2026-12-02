"""Check committed CC0 asset bytes match B07 without a local reference tree."""
import hashlib,json
from pathlib import Path
root=Path(__file__).resolve().parents[1]
m=json.loads((root/'third_party/kenney-car-kit.json').read_text(encoding='utf-8'))
for item in m['files']:
    p=root/m['destination']/item['path']
    if hashlib.sha256(p.read_bytes()).hexdigest()!=item['sha256']:
        raise ValueError('Asset checksum mismatch: '+item['path'])
print('[PASS] Kenney B07 asset checksums')
