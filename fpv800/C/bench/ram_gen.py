"""Isolate the timing effect of synchronous raw-camera logging. Keep the original bench immutable."""
from pathlib import Path
base=Path(__file__).resolve().parent
C=base.parent
s=(base/'run.py').read_text()
a=s.index('def trials(')
b=s.index('def input_record',a)
s=s[:a]+'''class RamSpool:
    def __init__(self,path,count):
        self.path=path
        self.buf=memoryview(bytearray(count*SIZE))
        self.offset=0
    def __enter__(self):
        # Dirty one byte per page before enabling streaming.
        for n in range(0,len(self.buf),4096):self.buf[n]=1
        return self
    def write(self,data):
        assert len(data)==SIZE
        self.buf[self.offset:self.offset+SIZE]=data
        self.offset+=SIZE
    def __exit__(self,*args):
        with self.path.open('xb') as f:
            assert f.write(self.buf[:self.offset])==self.offset
        self.buf.release()

def trials(full=False):
    for j,h in enumerate([480,360,480],1):
        yield Trial(f'confirmC-ram{j}','cam',h,30,960,True,h==480)

'''+s[b:]
a="with contextlib.closing(camera()) as reader,src.open('xb') as full:"
b="with RamSpool(src,t.n) as full,contextlib.closing(camera()) as reader:"
assert s.count(a)==1
s=s.replace(a,b).replace("full.write(frame['raw'])","full.write(frame['raw'])\n                    captured[-1]['stored_ns']=time.monotonic_ns()")
s=s.replace("record.update(encode_skips=","record.update(raw_log='preallocated RAM, flushed after camera close',encode_skips=")
s=s.replace("if a.preflight:\n        verify_inputs(run)","if a.preflight:\n        import shutil\n        assert shutil.disk_usage(ROOT).free>24*1024**3 and int(Path('/proc/meminfo').read_text().split('MemAvailable:')[1].split()[0])>8*1024**2\n        verify_inputs(run)")
(C/'build/ram_capture.py').write_text(s)
session=(C/'session.sh').read_text()
assert session.count('C/bench/run.py')==2
session=session.replace('C/bench/run.py','C/build/ram_capture.py').replace('/session-$arch-', '/session-ram$arch-').replace('cd "$(dirname "$0")/.."','cd "$(dirname "$0")/../.."')
(C/'build/ram_session.sh').write_text(session)
