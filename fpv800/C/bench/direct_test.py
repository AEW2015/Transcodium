"""No device access. Compare all submitted bytes and replay recorded RTL responses."""
import sys,ctypes as ct,json,tempfile
from pathlib import Path
from unittest.mock import patch
C=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(C.parent),str(C/'verify')]
from C.build import direct_capture as app
from test_cli import Camera,capture,COUNT,SELECT,SOURCE
from check_last import check_scene
assert __debug__
receipts=[]
with tempfile.TemporaryDirectory(dir=C/'build') as tmp:
    for h in (480,360):
        folder=C/f'verify/build/camera-{h}'
        seen=[]
        def stub(fd,cmd,request=None,mutable=None):
            assert fd==-1
            if cmd==app.lpc7.LPC7_RESET:return 0
            assert cmd==app.lpc7.LPC7_FRAME and mutable
            ip,op,fid,*tail=app.lpc7.FRAME.unpack(request)
            assert not any(tail)
            j=fid&0xffffff
            assert j==len(seen)
            seen.append(ip)
            assert ct.string_at(ip,3133440)==(folder/f'{j}.tiled').read_bytes()
            env=(folder/f'{j}.env').read_bytes()
            assert len(env)==524288
            ct.memmove(op,env,len(env))
            app.lpc7.FRAME.pack_into(request,0,ip,op,fid,1,2,0,783360,131072)
            return 0
        t=app.Trial('mock','cam',h,30,COUNT,True,h==480)
        with patch.object(app,'E',Path(tmp)),patch.object(app.fcntl,'ioctl',stub),patch.object(app,'camera',Camera),patch.object(app.crosslink_runner,'async_capture',capture):
            app.execute(-1,t,'simulation',None)
            assert len(set(seen))==1 and len(seen)==len(SELECT)
            assert (folder/'stream.obu').read_bytes()==(t.target/'stream.obu').read_bytes()
            with SOURCE.open('rb') as f:assert (t.target/'live.i420').read_bytes()==f.read(COUNT*app.SIZE)
            receipt=check_scene(t.target)
            receipts.append(receipt)
data=dict(status='PASS',scope='Offline submission against LPC7 fixture with all DMA bytes checked',replays=receipts,
          files={str(p.relative_to(C)):app.sha(p) for p in (C/'build/direct_capture.py',C/'bench/direct_submit.py',C/'fast/build/tiler.so',C/'fast/pack.py',C/'fast/tiler.cpp')})
(C/'results/direct-test.json').write_text(json.dumps(data,indent=2))
print('PASS',sum(x['pictures'] for x in receipts),'mocked transactions')
