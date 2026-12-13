"""Shared environment for ReFlux S1; no per-kit virtualenv or duplicate package installs."""
from __future__ import annotations
import hashlib, json, os, re, shutil, subprocess, sys, time
from pathlib import Path


def sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def write_json(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    tmp.replace(path)


def read_json(path: Path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def run(args, *, cwd=None, env=None, timeout=120, log=None, capture=False):
    args = [str(x) for x in args]
    print('> ' + subprocess.list2cmdline(args), flush=True)
    start = time.monotonic()
    # On Windows npm.cmd is a batch launcher; invoke it through cmd explicitly.
    actual = args
    if os.name == 'nt' and Path(args[0]).suffix.lower() in ('.cmd', '.bat'):
        actual = subprocess.list2cmdline([os.environ.get('COMSPEC', 'cmd.exe')]) + ' /d /s /c "' + subprocess.list2cmdline(args) + '"'
    if log:
        log = Path(log)
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open('wb') as f:
            result = subprocess.run(actual, cwd=cwd, env=env, stdout=f, stderr=subprocess.STDOUT, timeout=timeout)
        print(f'  exit={result.returncode} {time.monotonic()-start:.1f}s log={log}', flush=True)
        if result.returncode:
            print(log.read_text(encoding='utf-8', errors='replace')[-5000:], flush=True)
        result.check_returncode()
        return log.read_text(encoding='utf-8', errors='replace') if capture else None
    result = subprocess.run(actual, cwd=cwd, env=env, stdout=subprocess.PIPE if capture else None,
                            stderr=subprocess.PIPE if capture else None, timeout=timeout)
    if result.returncode and capture:
        print(result.stderr.decode('utf-8', 'replace'), flush=True)
    result.check_returncode()
    return result.stdout.decode('utf-8', 'replace') if capture else None


def shared_paths(setup: Path):
    return {
        'environment_root': setup / 'Environment',
        'python_environment': setup / 'Environment/python',
        'data_root': setup / 'Data',
        'cache_root': setup / 'Cache',
        'evidence_root': setup / 'Evidence',
        'pip_cache': setup / 'Cache/pip',
        'npm_cache': setup / 'Cache/npm',
    }


def executable(venv: Path):
    return venv / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')


def locate_sumo(explicit=''):
    candidates = []
    if explicit:
        candidates.append(Path(explicit))
    elif os.environ.get('SUMO_HOME'):
        candidates.append(Path(os.environ['SUMO_HOME']))
    else:
        found = shutil.which('sumo')
        if found:
            candidates.append(Path(found).resolve().parent.parent)
        for key in ('ProgramFiles', 'ProgramFiles(x86)'):
            if os.environ.get(key):
                candidates.append(Path(os.environ[key]) / 'Eclipse/Sumo')
    binary = 'sumo.exe' if os.name == 'nt' else 'sumo'
    for home in candidates:
        if (home / 'bin' / binary).is_file() and (home / 'tools/traci/__init__.py').is_file():
            return home.resolve(), (home / 'bin' / binary).resolve()
    raise RuntimeError('SUMO executable/tools not found. Set SUMO_HOME or pass -SumoHome <installation folder>.')


def configured_env(setup: Path, workspace: Path, sumo_home: Path):
    p = shared_paths(setup)
    env = os.environ.copy()
    env.update(PIP_CACHE_DIR=str(p['pip_cache']), npm_config_cache=str(p['npm_cache']),
               SUMO_HOME=str(sumo_home), REFLUX_SETUP_ROOT=str(setup), REFLUX_DATA_ROOT=str(p['data_root']),
               REFLUX_CACHE_ROOT=str(p['cache_root']), PYTHONNOUSERSITE='1')
    env.pop('PYTHONHOME', None)
    env['PYTHONPATH'] = os.pathsep.join(map(str, [workspace, workspace/'apps/urban-simulator/backend',
                                               workspace/'apps/command-center/backend', sumo_home/'tools']))
    env['PATH'] = os.pathsep.join([str(executable(p['python_environment']).parent), str(sumo_home/'bin'), env.get('PATH','')])
    return env


def prepare_shared(setup: Path, workspace: Path, sumo_home: Path, lock: Path, logs: Path):
    require(sys.version_info[:2] == (3, 12), f'Expected Python 3.12; got {sys.version.split()[0]}')
    paths = shared_paths(setup)
    for path in paths.values():
        if path != paths['python_environment']:
            path.mkdir(parents=True, exist_ok=True)
    for rel in ['Sources/OSM','Sources/GIS','Sources/Terrain','Sources/Infrastructure','Compiled','Manifests']:
        (paths['data_root']/rel).mkdir(parents=True, exist_ok=True)
    for rel in ['maps','downloads']:
        (paths['cache_root']/rel).mkdir(parents=True, exist_ok=True)
    venv = paths['python_environment']
    python = executable(venv)
    if not python.is_file():
        require(not venv.exists() or not any(venv.iterdir()), f'Incomplete shared environment: {venv}; repair this one, do not create another.')
        run([sys.executable, '-m', 'venv', venv], timeout=180)
    env = configured_env(setup, workspace, sumo_home)
    version = run([python,'-c','import sys; print("%s.%s" % sys.version_info[:2])'],env=env,capture=True).strip()
    require(version=='3.12', f'Shared Python is {version}, expected 3.12')
    expected = {}
    for line in lock.read_text(encoding='utf-8-sig').splitlines():
        line=line.strip()
        if not line or line.startswith('#'): continue
        match=re.fullmatch(r'([A-Za-z0-9_.-]+)==([^\s]+)',line)
        require(match, f'Unpinned foundation requirement: {line}')
        expected[match[1].lower().replace('_','-')]=match[2]
    probe = 'import importlib.metadata as m,json; print(json.dumps({d.metadata["Name"].lower().replace("_","-"):d.version for d in m.distributions()}))'
    installed=json.loads(run([python,'-c',probe],env=env,capture=True))
    if any(installed.get(k)!=v for k,v in expected.items()):
        run([python,'-m','pip','install','--disable-pip-version-check','--no-input','-r',lock],env=env,timeout=1200,log=logs/'pip-install.log')
    run([python,'-m','pip','check'],env=env,log=logs/'pip-check.log')
    installed=json.loads(run([python,'-c',probe],env=env,capture=True))
    require(all(installed.get(k)==v for k,v in expected.items()), 'Foundation lock version mismatch')
    freeze=run([python,'-m','pip','freeze'],env=env,capture=True)
    (logs/'pip-freeze.txt').write_text(freeze,encoding='utf-8')
    config = {'schema_version':1,'workspace':str(workspace),'setup_root':str(setup),
              **{k:str(v) for k,v in paths.items()},'python':str(python),'sumo_home':str(sumo_home),
              'foundation_lock_sha256':sha(lock)}
    write_json(paths['environment_root']/'config/reflux.local.json', config)
    return python, env


def verify_shared(setup: Path, workspace: Path, sumo_home: Path, lock: Path):
    config=read_json(setup/'Environment/config/reflux.local.json')
    expected=shared_paths(setup)
    require(Path(config['workspace']).resolve()==workspace and Path(config['setup_root']).resolve()==setup,'Shared config points to another workspace')
    for k,v in expected.items():
        require(Path(config[k]).resolve()==v.resolve(),f'Shared config mismatch: {k}')
    require(config['foundation_lock_sha256']==sha(lock),'Shared foundation lock changed: run Apply')
    require(Path(config['sumo_home']).resolve()==sumo_home,'SUMO installation changed: run Apply')
    python=executable(expected['python_environment'])
    require(python.is_file(),'Shared interpreter missing')
    env=configured_env(setup,workspace,sumo_home)
    run([python,'-c','import sys,traci,sumolib; assert sys.version_info[:2]==(3,12); print(sys.executable, traci.__file__)'],env=env,cwd=workspace)
    return python,env


def doctor_cli():
    import argparse
    parser=argparse.ArgumentParser(description='Check the single shared ReFlux S1 environment')
    parser.add_argument('--setup',required=True)
    parser.add_argument('--workspace',required=True)
    parser.add_argument('--sumo-home',default='')
    args=parser.parse_args()
    setup=Path(args.setup).resolve(); workspace=Path(args.workspace).resolve()
    config=read_json(setup/'Environment/config/reflux.local.json')
    home,binary=locate_sumo(args.sumo_home or config['sumo_home'])
    python,env=verify_shared(setup,workspace,home,workspace/'locks/s1/requirements.lock.txt')
    run([python,'-m','pip','check'],env=env)
    run([binary,'--version'],env=env)
    run(['node','--version'],env=env)
    npm=shutil.which('npm.cmd' if os.name=='nt' else 'npm')
    require(npm,'npm missing');run([npm,'--version'],env=env)
    print(json.dumps({'status':'PASS','python':str(python),'free_bytes':shutil.disk_usage(setup).free},ensure_ascii=False))

if __name__=='__main__':
    doctor_cli()
