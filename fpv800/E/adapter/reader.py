"""Read only committed H/K DDR counters using one isolated helper per session.

The paired capture owns the board lock and the stock driver fd throughout.
Run 'python3 -B E/adapter/reader.py --probe' under that lock to test only
read-only mapping and unmapping. The probe performs zero register loads.
"""
from contextlib import contextmanager
import ctypes as ct
import importlib.util
import json
import mmap
import os
from pathlib import Path
import select
import stat
import struct
import subprocess
import sys
import threading

SOURCE=Path(__file__).resolve()
WORKER=SOURCE==Path('/reader.py')
TELEMETRY=Path('/telemetry.py') if WORKER else SOURCE.parents[2]/'J/ddr/telemetry.py'
spec=importlib.util.spec_from_file_location('fpv800_ddr_telemetry',TELEMETRY)
t=importlib.util.module_from_spec(spec)
spec.loader.exec_module(t)
_check=t._check
IMAGE='cpnx-rtl-cosim:26.04'
_lock=threading.Lock()
_local=threading.local()


def _check_driver():
    _check((t.PCI/'driver').resolve(strict=True).name=='lpc7','expected bound lpc7 device')


def _probe(resource):
    _check(sys.byteorder=='little' and os.uname().machine=='x86_64','requires x86-64')
    # Verify the dependency without invoking any loads.
    getattr(ct.CDLL('libatomic.so.1'),'__atomic_load_4')
    fd=os.open(resource,os.O_RDONLY|os.O_CLOEXEC|os.O_NOFOLLOW)
    try:
        _check(os.fstat(fd).st_size==4096,'expected 4096-byte BAR')
        with mmap.mmap(fd,4096,flags=mmap.MAP_SHARED,prot=mmap.PROT_READ):
            pass
    finally:os.close(fd)


def _validate(fid,previous):
    _check(type(fid) is int and 0<=fid<1<<62 and ((fid>>56)&31 in (0,1,2,3,4,8,9,16,17,24,25)),
           'unsupported frame ID')
    _check(previous is None or (type(previous) is int and 0<=previous<1<<32),'invalid generation')


def _completion(sub,previous):
    fid=sub.frame_id
    _validate(fid,previous)
    body=sub.envelope
    _check(sub.c2h_words==131072 and len(body)==524288,'need full FRAME completion')
    magic,end,reserved=struct.unpack_from('<IIQ',body,len(body)-16)
    prefix=61440*8
    _check(magic==0x37525043 and not reserved and prefix+40<=end<=prefix+8224 and end%8==0,
           'missing FRAME trailer')
    frame,size,key,q,profile=struct.unpack_from('<QHBBI',body,end-16)
    _check((frame,key,q,profile)==(fid,(fid>>61)&1,160,0x43383030),'FRAME identity mismatch')
    _check(1<=size<=8192 and end==prefix+32+(size+7)//8*8,'FRAME length mismatch')
    return fid


def _serve(probe_only,fixture=None):
    # Production CLI never accepts a resource path or offset. Fixtures used by
    # test_reader.py are ordinary files in a separate local Python process.
    if fixture is None:
        _check_driver()
        resource=t.PCI/'resource0'
    else:resource=fixture
    _probe(resource)
    print('PROBE_OK' if probe_only else 'READY',flush=True)
    if probe_only:return
    sequence=0
    while True:
        line=sys.stdin.buffer.readline(160)
        if not line:return
        _check(line.endswith(b'\n'),'invalid command length')
        seq,fid,previous=json.loads(line)
        _check(type(seq) is int and seq==sequence,'request sequence mismatch')
        _validate(fid,previous)
        if fixture is None:_check_driver()
        # The helper checks DONE, SESSION_RESET and both ID words before
        # any counter reads. All accesses are aligned atomic DWORD loads.
        values=t._mapped_sample(resource,fid,previous)
        print(json.dumps([seq,fid,values],separators=(',',':')),flush=True)
        sequence+=1


def _command(probe_only):
    return ['docker','run','--rm','-i','--pull','never','--network','none','--read-only',
            '--cap-drop','ALL','--security-opt','no-new-privileges','--user','0:0',
            '--pids-limit','16','--cpus','1','--memory','96m','--memory-swap','96m',
            '--mount',f'type=bind,src={SOURCE},dst=/reader.py,readonly',
            '--mount',f'type=bind,src={TELEMETRY},dst=/telemetry.py,readonly',
            '--entrypoint','/usr/bin/python3',IMAGE,'-I','-B','-u','/reader.py',
            '--worker-probe' if probe_only else '--worker']


def _receive(proc,timeout):
    if not select.select([proc.stdout],[],[],timeout)[0]:
        raise TimeoutError('DDR reader timed out')
    line=proc.stdout.readline(1024)
    if not line.endswith(b'\n'):raise RuntimeError('DDR reader stopped or malformed response')
    return line.strip()


class _Client:
    def __init__(self,proc):
        self.proc=proc
        self.sequence=0

    def request(self,fid,previous):
        _validate(fid,previous)
        self.proc.stdin.write((json.dumps([self.sequence,fid,previous])+'\n').encode('ascii'))
        self.proc.stdin.flush()
        seq,received,values=json.loads(_receive(self.proc,5))
        _check(seq==self.sequence and received==fid,'reply identity mismatch')
        _check(type(values) is dict and set(values)==set(t.NAMES) and
               all(type(x) is int and 0<=x<1<<32 for x in values.values()),'counter response format')
        self.sequence+=1
        return values


@contextmanager
def _open(command,probe_only):
    proc=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,close_fds=True)
    try:
        _check(_receive(proc,30)==(b'PROBE_OK' if probe_only else b'READY'),'reader startup')
        yield _Client(proc)
        proc.stdin.close()
        _check(proc.wait(timeout=10)==0,'DDR reader did not exit cleanly')
    finally:
        if not proc.stdin.closed:proc.stdin.close()
        try:proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.terminate()
            try:proc.wait(timeout=5)
            except subprocess.TimeoutExpired:proc.kill();proc.wait()
        proc.stdout.close()


@contextmanager
def session():
    """Open once inside the host's board lock, outside every measured frame."""
    if not _lock.acquire(blocking=False):raise RuntimeError('DDR reader already open')
    try:
        with _open(_command(False),False) as client:
            _local.active=(os.getpid(),client)
            try:yield
            finally:del _local.active
    finally:_lock.release()


def snapshot(fd,sub,previous_generation=None):
    """Call only after successfully parsing the corresponding FRAME packet."""
    pid,client=getattr(_local,'active',(None,None))
    _check(os.getpid()==pid,'no reader session in calling thread')
    fid=_completion(sub,previous_generation)
    info=os.fstat(fd)
    _check(stat.S_ISCHR(info.st_mode) and os.path.samestat(info,t.NODE.lstat()),'wrong driver fd')
    _check_driver()
    return client.request(fid,previous_generation)


if __name__=='__main__':
    if WORKER and sys.argv[1:] in (['--worker'],['--worker-probe']):
        _serve(sys.argv[1]=='--worker-probe')
    elif not WORKER and sys.argv[1:]==['--probe']:
        with _open(_command(True),True):pass
        print('Read-only BAR mapping succeeded. No registers read.')
    else:raise SystemExit('usage: python3 -B E/adapter/reader.py --probe')
