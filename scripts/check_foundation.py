"""C1 static repository gate; no product runtime claim."""
import json, subprocess, hashlib, re
from pathlib import Path
R=Path(__file__).resolve().parents[1]
def main():
    required=['AGENTS.md','CONTRIBUTING.md','docs/development/WORKFLOW.md','docs/development/CURRENT_STATE.md','docs/development/QUALITY_GATES.md','docs/architecture/GD0_C_ARCHITECTURE.md','docs/architecture/DATA_OWNERSHIP.md','third_party/REFERENCE_MANIFEST.json','apps/urban-simulator/godot/README.md','apps/command-center/backend/README.md','shared/contracts/README.md','config/engine.example.json']
    for path in required: assert (R/path).is_file(), path
    assert len(list((R/'docs/architecture/adr').glob('ADR-*.md'))) >= 12
    for path in (R/'locks/gd0-b').glob('*.json'): json.loads(path.read_text(encoding='utf-8'))
    locks=R/'locks/gd0-b'; expected=json.loads((locks/'CHECKSUMS.json').read_text())
    # Git autocrlf may normalize text; lock evidence files have -text via .gitattributes.
    for name,digest in expected.items(): assert hashlib.sha256((locks/name).read_bytes()).hexdigest()==digest, name
    pk=json.loads((locks/'package.json').read_text()); pl=json.loads((locks/'package-lock.json').read_text())['packages']['']
    for key in ['name','version','dependencies','devDependencies']: assert pk[key]==pl[key], key
    files=subprocess.check_output(['git','-C',str(R),'ls-files','-z']).decode().split('\0')
    for f in files:
        parts=Path(f).parts
        assert not set(parts)&{'.venv','node_modules','.godot','_reference_ReFlux','_setup_ReFlux'}, f
        assert not re.search(r'GD0[ABC].*evidence.*\.zip$',f,re.I), f
        assert not f.endswith(('.pem','.key','.sqlite3','.db')),f
    print('[PASS] C1 static repository checks (not runtime)')
if __name__=='__main__': main()
