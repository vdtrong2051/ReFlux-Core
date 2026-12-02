"""Two-phase containment handshake before executing the managed target."""
import json
import os
import runpy
import sys
from pathlib import Path


def expect(message):
    # Unbuffered reads preserve subsequent stdin shutdown bytes for the target.
    return all(os.read(0,1)==bytes((c,)) for c in message)


if __name__=='__main__':
    if not expect(b'GO\n'):raise SystemExit(2)
    path=os.environ.pop('REFLUX_CHILD_ATTESTATION',None)
    if not path:raise SystemExit('missing interpreter attestation path')
    from reflux_process import publish_attestation
    import time
    marker=Path(path)
    publish_attestation(marker,{'pid':os.getpid(),'executable':sys.executable,'prefix':sys.prefix,'version':list(sys.version_info[:3])},time.monotonic()+10,suffix='.child.tmp')
    if not expect(b'RUN\n'):raise SystemExit(3)
    script=Path(sys.argv[1]).resolve();sys.argv=sys.argv[1:];sys.path.insert(0,str(script.parent))
    runpy.run_path(str(script),run_name='__main__')
