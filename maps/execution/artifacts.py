"""Immutable stage receipts, verified reuse and bounded publication recovery."""
from __future__ import annotations
from contextlib import contextmanager
from pathlib import Path
import datetime as dt
import hashlib,json,os,shutil,time,uuid


def encoded(value):
    return (json.dumps(value,sort_keys=True,ensure_ascii=False,allow_nan=False,separators=(',',':'))+'\n').encode('utf8')


def digest(value):return hashlib.sha256(encoded(value)).hexdigest()
def sha(path):
    with Path(path).open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()
def read(path):return json.loads(Path(path).read_text(encoding='utf-8-sig'))
def save(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True);tmp=path.with_name(path.name+'.tmp-'+uuid.uuid4().hex)
    try:tmp.write_bytes(encoded(value));tmp.replace(path)
    finally:tmp.unlink(missing_ok=True)


class InvalidArtifact(ValueError):pass


def files(folder):
    result={}
    for p in sorted(Path(folder).rglob('*')):
        if p.is_symlink():raise InvalidArtifact('symlink in stage: '+str(p))
        if p.is_file() and p!=Path(folder)/'receipt.json':result[p.relative_to(folder).as_posix()]=sha(p)
    return result


def verify(folder,stage=None,inputs=None):
    folder=Path(folder);receipt=folder/'receipt.json'
    if folder.is_symlink() or not receipt.is_file():raise InvalidArtifact('missing/unsafe stage receipt: '+str(folder))
    row=read(receipt)
    if row.get('schema') not in (1,2):raise InvalidArtifact('unsupported receipt schema')
    if row['schema']==2 and (row.get('key')!=digest(row.get('inputs')) or row.get('status')!='PASS' or not isinstance(row.get('timing'),dict)):raise InvalidArtifact('incomplete stage receipt')
    if stage is not None and row.get('stage')!=stage:raise InvalidArtifact('stage name mismatch')
    if inputs is not None and row.get('inputs')!=inputs:raise InvalidArtifact('stage input identity mismatch')
    if row.get('status','PASS')!='PASS':raise InvalidArtifact('stage not published PASS')
    if row.get('key') is not None and row['key']!=digest(row['inputs']):raise InvalidArtifact('receipt key mismatch')
    if not row.get('files') or files(folder)!=row['files']:raise InvalidArtifact('stage output inventory/hash mismatch: '+str(folder))
    for name in row['files']:
        p=folder/name
        if Path(name).is_absolute() or not p.resolve().is_relative_to(folder.resolve()):raise InvalidArtifact('unsafe stage member')
    return row


def publish(source,target):
    source,target=Path(source),Path(target)
    if source.resolve().parent!=target.resolve().parent:raise InvalidArtifact('stage publication must stay in its artifact parent')
    for attempt in range(8):
        if target.exists():raise InvalidArtifact('published artifact already exists: '+str(target))
        try:source.rename(target);return
        except PermissionError as exc:
            if os.name!='nt' or getattr(exc,'winerror',None) not in (5,32,33) or attempt==7:raise
            time.sleep(min(.1*2**attempt,2.))


def process_alive(pid):
    if os.name=='nt':
        import ctypes
        api=ctypes.WinDLL('kernel32',use_last_error=True);api.OpenProcess.restype=ctypes.c_void_p
        handle=api.OpenProcess(0x1000,False,int(pid))
        if not handle:return ctypes.get_last_error()==5
        code=ctypes.c_ulong();api.GetExitCodeProcess(ctypes.c_void_p(handle),ctypes.byref(code));api.CloseHandle(ctypes.c_void_p(handle));return code.value==259
    try:os.kill(pid,0);return True
    except ProcessLookupError:return False
    except PermissionError:return True


@contextmanager
def lock(path):
    path=Path(path)
    for _ in range(2):
        try:
            with path.open('x',encoding='utf8') as stream:json.dump({'pid':os.getpid()},stream)
            break
        except FileExistsError:
            row=read(path)
            if process_alive(row['pid']):raise RuntimeError('stage already running: '+str(path))
            path.unlink()
    else:raise RuntimeError('stage lock unavailable')
    try:yield
    finally:path.unlink(missing_ok=True)


class StageStore:
    def __init__(self,root):self.root=Path(root);self.root.mkdir(parents=True,exist_ok=True)
    def path(self,stage,inputs):
        if not stage or any(c not in 'abcdefghijklmnopqrstuvwxyz0123456789_-' for c in stage):raise ValueError('invalid stage name')
        return self.root/stage/digest(inputs)
    def run(self,stage,inputs,build,*,resume=True,fault=None):
        target=self.path(stage,inputs);target.parent.mkdir(parents=True,exist_ok=True)
        with lock(target.with_suffix('.lock')):
            return self.run_at(target,stage,inputs,build,resume=resume,fault=fault)
    def run_at(self,target,stage,inputs,build,*,resume=True,fault=None):
        target=Path(target);target.parent.mkdir(parents=True,exist_ok=True);key=digest(inputs)
        if target.exists():return target,verify(target,stage,inputs)
        if resume:
            for old in sorted(target.parent.glob('.work-'+target.name+'-*')):
                if not (old/'receipt.json').is_file():continue
                try:row=verify(old,stage,inputs)
                except (InvalidArtifact,ValueError,KeyError,OSError):continue
                publish(old,target);return target,row
        if build is None:raise FileNotFoundError('no verified checkpoint: '+str(target))
        attempt=uuid.uuid4().hex;tmp=target.parent/('.work-'+target.name+'-'+attempt);tmp.mkdir()
        state=self.root/'attempts'/stage/key/(attempt+'.json');start=time.monotonic();started=dt.datetime.now(dt.timezone.utc).isoformat()
        def status(value,**extra):save(state,{'stage':stage,'key':key,'target':str(target),'work':str(tmp),'status':value,'started_at':started,'elapsed_s':time.monotonic()-start,**extra})
        status('RUNNING')
        try:
            detail=build(tmp);inventory=files(tmp)
            if not inventory:raise InvalidArtifact('empty stage output')
            row={'schema':2,'stage':stage,'key':key,'inputs':inputs,'status':'PASS','files':inventory,'detail':detail,'timing':{'started_at':started,'elapsed_s':time.monotonic()-start}}
            save(tmp/'receipt.json',row);verify(tmp,stage,inputs)
            if fault:fault('after_receipt',tmp)
            publish(tmp,target);status('PASS');return target,row
        except BaseException as exc:
            status('INTERRUPTED' if isinstance(exc,(KeyboardInterrupt,SystemExit)) else 'FAIL',error=repr(exc));raise
    def bind(self,source,target):
        source,target=Path(source),Path(target);row=verify(source)
        if target.exists():
            other=verify(target,row['stage'],row['inputs'])
            if other['files']!=row['files']:raise InvalidArtifact('immutable binding changed')
            return target,other
        tmp=target.parent/('.work-'+target.name+'-'+uuid.uuid4().hex);target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copytree(source,tmp);verify(tmp,row['stage'],row['inputs']);publish(tmp,target);return target,row
