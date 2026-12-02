"""Verify derived product lock against unchanged B09 package tree. No resolution or upgrades."""
import argparse,json,hashlib,subprocess,shutil
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
F=ROOT/'apps/command-center/frontend';B=ROOT/'locks/gd0-b'

def check(ok,why):
    if not ok:raise RuntimeError(why)

def derive(package,lock):
    root=lock['packages'][''];p=dict(package)
    check(all(p[k]==root[k] for k in ('name','version','dependencies','devDependencies')),'B09 package and lock root mismatch')
    p['name']='reflux-command-center';p['version']='0.1.0';p['type']='module';p['scripts']={'dev':'vite','typecheck':'tsc --noEmit','build':'vite build','test':'node --test --test-reporter=tap tests/contracts.test.mjs tests/feed.test.mjs'}
    for kind in ('dependencies','devDependencies'):
        p[kind]={n:lock['packages']['node_modules/'+n]['version'] for n in package[kind]}
    result={**lock,'name':p['name'],'version':p['version'],'packages':{**lock['packages'],'':{**root,**{k:p[k] for k in ('name','version','dependencies','devDependencies')}}}}
    return p,result


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--installed',action='store_true');a=parser.parse_args()
    checks=json.loads((B/'CHECKSUMS.json').read_text());check(all(hashlib.sha256((B/n).read_bytes()).hexdigest()==v for n,v in checks.items()),'B09 original raw bytes differ')
    base=json.loads((B/'package.json').read_text());lock=json.loads((B/'package-lock.json').read_text());p,l=derive(base,lock)
    check(json.loads((F/'package.json').read_text())==p,'product package differs from B09 derivation');check(json.loads((F/'package-lock.json').read_text())==l,'product lock differs from B09 derivation')
    if a.installed:
        stack=json.loads((B/'tech_stack_lock.json').read_text());npm=shutil.which('npm.cmd') or shutil.which('npm');node=shutil.which('node')
        check(node and npm,'node/npm missing')
        check(subprocess.check_output([node,'--version'],text=True).strip()==stack['node'],'Node differs from B09')
        check(subprocess.check_output([npm,'--version'],text=True).strip()==stack['npm'],'npm differs from B09')
        for path,entry in l['packages'].items():
            if not path:continue
            manifest=F/path/'package.json'
            if manifest.exists():check(json.loads(manifest.read_text(encoding='utf-8'))['version']==entry['version'],'installed package version differs: '+path)
            elif not entry.get('optional'):raise RuntimeError('required package missing '+path)
        subprocess.run([npm,'--prefix',str(F),'ls','--all'],check=True,stdout=subprocess.DEVNULL)
    print('[PASS] exact B09 package tree; product root metadata only')
if __name__=='__main__':main()
