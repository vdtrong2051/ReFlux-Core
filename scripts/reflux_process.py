"""Owned process lifecycle. Windows Job Objects contain descendants, not image names/PIDs."""
import ctypes
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path


class Job:
    def __init__(self):
        self.handle = None
        if os.name != 'nt':
            return
        from ctypes import wintypes as w
        class BasicLimit(ctypes.Structure):
            _fields_ = [('PerProcessUserTimeLimit', ctypes.c_int64), ('PerJobUserTimeLimit', ctypes.c_int64), ('LimitFlags', w.DWORD), ('MinimumWorkingSetSize', ctypes.c_size_t), ('MaximumWorkingSetSize', ctypes.c_size_t), ('ActiveProcessLimit', w.DWORD), ('Affinity', ctypes.c_size_t), ('PriorityClass', w.DWORD), ('SchedulingClass', w.DWORD)]
        class IO(ctypes.Structure):
            _fields_ = [(x, ctypes.c_uint64) for x in ('ReadOperationCount','WriteOperationCount','OtherOperationCount','ReadTransferCount','WriteTransferCount','OtherTransferCount')]
        class Extended(ctypes.Structure):
            _fields_ = [('BasicLimitInformation', BasicLimit), ('IoInfo', IO), ('ProcessMemoryLimit', ctypes.c_size_t), ('JobMemoryLimit', ctypes.c_size_t), ('PeakProcessMemoryUsed', ctypes.c_size_t), ('PeakJobMemoryUsed', ctypes.c_size_t)]
        class Accounting(ctypes.Structure):
            _fields_ = [(x, ctypes.c_int64) for x in ('TotalUserTime','TotalKernelTime','ThisPeriodTotalUserTime','ThisPeriodTotalKernelTime')] + [(x,w.DWORD) for x in ('TotalPageFaultCount','TotalProcesses','ActiveProcesses','TotalTerminatedProcesses')]
        k = ctypes.WinDLL('kernel32', use_last_error=True)
        k.CreateJobObjectW.argtypes=[ctypes.c_void_p,w.LPCWSTR];k.CreateJobObjectW.restype=w.HANDLE
        k.SetInformationJobObject.argtypes=[w.HANDLE,ctypes.c_int,ctypes.c_void_p,w.DWORD];k.SetInformationJobObject.restype=w.BOOL
        k.AssignProcessToJobObject.argtypes=[w.HANDLE,w.HANDLE];k.AssignProcessToJobObject.restype=w.BOOL
        k.IsProcessInJob.argtypes=[w.HANDLE,w.HANDLE,ctypes.POINTER(w.BOOL)];k.IsProcessInJob.restype=w.BOOL
        k.QueryInformationJobObject.argtypes=[w.HANDLE,ctypes.c_int,ctypes.c_void_p,w.DWORD,ctypes.c_void_p];k.QueryInformationJobObject.restype=w.BOOL
        k.CloseHandle.argtypes=[w.HANDLE];k.CloseHandle.restype=w.BOOL
        self.k,self.Accounting=k,Accounting
        self.handle=k.CreateJobObjectW(None,None)
        if not self.handle:raise ctypes.WinError(ctypes.get_last_error())
        ext=Extended();ext.BasicLimitInformation.LimitFlags=0x2000 # KILL_ON_JOB_CLOSE; no breakaway
        if not k.SetInformationJobObject(self.handle,9,ctypes.byref(ext),ctypes.sizeof(ext)):
            err=ctypes.WinError(ctypes.get_last_error());self.close();raise err

    def assign(self, proc):
        if self.handle and not self.k.AssignProcessToJobObject(self.handle,int(proc._handle)):
            raise ctypes.WinError(ctypes.get_last_error())

    def contains(self, proc):
        if not self.handle:return None
        from ctypes import wintypes as w
        member=w.BOOL()
        if not self.k.IsProcessInJob(int(proc._handle),self.handle,ctypes.byref(member)):
            raise ctypes.WinError(ctypes.get_last_error())
        return bool(member.value)

    def count(self):
        if self.handle:
            a=self.Accounting()
            if not self.k.QueryInformationJobObject(self.handle,1,ctypes.byref(a),ctypes.sizeof(a),None):raise ctypes.WinError(ctypes.get_last_error())
            return a.ActiveProcesses
        return None

    def close(self):
        if self.handle:
            self.k.CloseHandle(self.handle);self.handle=None


def interpreter_launch(python, env=None):
    """Use actual Windows interpreter, not the venv process redirector.

    Mirrors CPython 3.12 multiprocessing's venv spawn mechanism (bpo-35797).
    Preserve virtual environment resolution; independently attest PID/prefix.
    """
    python=Path(os.path.abspath(python));child_env=dict(os.environ if env is None else env)
    if os.path.normcase(str(python))!=os.path.normcase(os.path.abspath(sys.executable)):
        raise RuntimeError('managed interpreter must match supervisor runtime')
    executable=python
    if os.name=='nt':
        base=Path(os.path.abspath(sys._base_executable))
        if not base.is_file():raise RuntimeError('base Python interpreter not found')
        if os.path.normcase(str(base))!=os.path.normcase(str(python)):
            child_env['__PYVENV_LAUNCHER__']=str(python)
            executable=base
        else:child_env.pop('__PYVENV_LAUNCHER__',None)
    return executable,child_env


def validate_interpreter(row,pid,python,prefix,version):
    if type(row.get('pid')) is not int or row['pid']!=pid:
        raise RuntimeError('actual interpreter PID differs from owned process')
    if Path(row['executable']).resolve()!=Path(python).resolve() or Path(row['prefix']).resolve()!=Path(prefix).resolve() or row['version']!=list(version):
        raise RuntimeError('owned interpreter environment differs from supervisor')


def handoff_io(operation, deadline, label, *, missing=False, alive=None, retry_stats=None):
    """Bounded retry of file-sharing/visibility failures only, not protocol errors.

    Windows can report ERROR_ACCESS_DENIED, SHARING_VIOLATION or LOCK_VIOLATION
    after an atomic rename (including a short external scanner hold). Attempt
    the operation itself instead of treating exists() as a readiness guarantee.
    Never grant RUN on a timeout, invalid JSON, PID mismatch or failed Job check.
    """
    delay=.025
    while True:
        if alive is not None:alive()
        try:return operation()
        except OSError as exc:
            transient=isinstance(exc,PermissionError) or getattr(exc,'winerror',None) in (5,32,33) or (missing and isinstance(exc,FileNotFoundError))
            if not transient:raise
            if retry_stats is not None:retry_stats[label]=retry_stats.get(label,0)+1
            left=deadline-time.monotonic()
            if left<=0:raise RuntimeError(f'{label} timed out: {type(exc).__name__} errno={exc.errno} winerror={getattr(exc,"winerror",None)}') from exc
            time.sleep(min(delay,left));delay=min(delay*1.5,.25)


def publish_attestation(marker,row,deadline,*,suffix,alive=None,retry_stats=None):
    """Publish only closed, complete JSON; retry exclusive open and rename.

    Distinct child/parent temporary names; no overwrite of partially written
    data, no delete of a previous/foreign marker. Caller owns a fresh folder.
    """
    marker=Path(marker);tmp=marker.with_name(marker.name+suffix)
    def open_tmp():return tmp.open('x',encoding='utf-8')
    with handoff_io(open_tmp,deadline,'attestation temporary open',alive=alive,retry_stats=retry_stats) as f:
        json.dump(row,f,indent=2)
    handoff_io(lambda:tmp.replace(marker),deadline,'attestation atomic publish',alive=alive,retry_stats=retry_stats)


def read_attestation(marker,deadline,alive,retry_stats=None):
    raw=handoff_io(lambda:Path(marker).read_text(encoding='utf-8'),deadline,'attestation read',missing=True,alive=alive,retry_stats=retry_stats)
    row=json.loads(raw)
    if not isinstance(row,dict):raise RuntimeError('invalid interpreter attestation object')
    return row


class Owned:
    def __init__(self, python, script, args, log, env=None, *, isolate_console=False):
        self.job=Job();self.proc=None;self.log=None;self.attestation=None;self.job_verified=False
        try:
            log=Path(log).resolve();marker=log.with_name(log.name+'.job.json')
            def absent():
                try:marker.lstat()
                except FileNotFoundError:return True
                raise RuntimeError('interpreter attestation path already exists')
            handoff_io(absent,time.monotonic()+5,'attestation path preflight')
            executable,child_env=interpreter_launch(python,env)
            child_env['REFLUX_CHILD_ATTESTATION']=str(marker)
            self.log=handoff_io(lambda:log.open('wb'),time.monotonic()+5,'owned console open')
            # No managed code runs until explicit Job assignment AND PID/env attestation.
            self.proc=subprocess.Popen([str(executable),str(Path(__file__).with_name('reflux_child.py')),str(script),*map(str,args)],stdin=subprocess.PIPE,stdout=self.log,stderr=subprocess.STDOUT,env=child_env,**({'start_new_session':True} if os.name!='nt' else ({'creationflags':subprocess.CREATE_NEW_PROCESS_GROUP} if isolate_console else {})))
            self.job.assign(self.proc)
            self.proc.stdin.write(b'GO\n');self.proc.stdin.flush()
            retries={}
            def alive():
                if self.proc.poll() is not None:raise RuntimeError('interpreter exited before attestation; inspect '+str(log))
            row=read_attestation(marker,time.monotonic()+15,alive,retries)
            validate_interpreter(row,self.proc.pid,python,sys.prefix,sys.version_info[:3])
            member=self.job.contains(self.proc)
            if os.name=='nt' and (member is not True or self.job.count()<1):raise RuntimeError('actual interpreter is not in explicit owned Windows Job')
            self.job_verified=member is True;self.attestation={**row,'owned_pid':self.proc.pid,'explicit_job_verified':self.job_verified}
            self.attestation['handoff_retries']=retries.copy()
            publish_attestation(marker,self.attestation,time.monotonic()+5,suffix='.parent.tmp',alive=alive,retry_stats=retries)
            alive()
            self.proc.stdin.write(b'RUN\n');self.proc.stdin.flush()
        except BaseException:
            try:
                if self.proc and self.proc.poll() is None:self.proc.kill();self.proc.wait(timeout=5)
            finally:
                self.job.close()
                if self.proc and self.proc.stdin and not self.proc.stdin.closed:self.proc.stdin.close()
                if self.log:self.log.close()
            raise

    def stop(self, timeout=25):
        p=self.proc;forced=False
        try:
            if p.poll() is None:
                try:p.stdin.write(b'stop\n');p.stdin.flush();p.stdin.close()
                except OSError:pass
                try:p.wait(timeout=timeout)
                except subprocess.TimeoutExpired:forced=True
            # A clean launcher exit alone is not sufficient: check the actual Windows Job.
            deadline=time.monotonic()+5
            while not forced and self.job.count() not in (None,0) and time.monotonic()<deadline:time.sleep(.1)
            remaining=self.job.count()
            if remaining not in (None,0):forced=True
            if forced:
                if os.name=='nt':self.job.close()
                elif p.poll() is None:os.killpg(p.pid,signal.SIGKILL)
                if p.poll() is None:p.wait(timeout=8)
            return {'pid':p.pid,'interpreter_pid':self.attestation['pid'],'job_verified':self.job_verified,'exit':p.returncode,'forced':forced,'job_active_before_cleanup':remaining,'clean':not forced and p.returncode==0 and remaining in (None,0) and (os.name!='nt' or self.job_verified)}
        finally:
            self.job.close()
            if p.stdin and not p.stdin.closed:p.stdin.close()
            self.log.close()



class ManagedGuiControl:
    """Cooperative Godot control, scoped to a new private session directory.

    Godot writes owner-ready after applying the initial state (or demo tick 10).
    Python creates stop-request, Godot follows its normal WebSocket close path.
    The caller still checks exit status, TraCI cleanup and the explicit Job count.
    """
    def __init__(self, directory):
        self.directory=Path(directory).resolve()
        self.directory.mkdir(exist_ok=False)
        self.ready_path=self.directory/'owner-ready'
        self.stop_path=self.directory/'stop-request'
        self.ready_notified=False
        self.stop_sent=False

    def poll(self, stopping, on_ready=None):
        if stopping and not self.stop_sent:
            with self.stop_path.open('xb'):
                pass
            self.stop_sent=True
            return True
        if not stopping and not self.ready_notified and self.ready_path.is_file():
            if on_ready is not None:on_ready()
            self.ready_notified=True
        return False
