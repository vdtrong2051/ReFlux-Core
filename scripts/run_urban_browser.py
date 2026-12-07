"""Node/Edge child of ReFlux's existing Windows Job Object.
Inherit the attested stdin pipe so the parent can request cooperative shutdown."""
import subprocess, sys
def main():
    try:return subprocess.call(sys.argv[1:],stdin=sys.stdin.buffer)
    except KeyboardInterrupt:return 0
    except Exception as exc:print('[FAIL browser launcher]',str(exc),flush=True);return 1
if __name__=='__main__':sys.exit(main())
