"""Confirm rejection of invalid runtime profiles and non-neutral transport fill."""
from pathlib import Path
from tempfile import TemporaryDirectory
import subprocess,re
from lpc7a import frame_id

root=Path(__file__).parent/'build'
source=(root/'dma/0.tiled').read_bytes()
fid=frame_id(7,640,360)
with TemporaryDirectory(dir=root) as tmp:
    src=Path(tmp)/'fault.tiled'
    dest=Path(tmp)/'should_not_exist.env'
    for label,trial,flip in (('invalid-geometry',5<<56,None),('reserved-id-bit',1<<61,None),
                             ('first-fill-word',fid,640*384*3//2),('last-fill-word',fid,len(source)-4)):
        data=bytearray(source)
        if flip is not None:
            assert data[flip]==128
            data[flip]^=1
        src.write_bytes(data)
        cp=subprocess.run([root/'req/Vdma_bench_wide',src,dest,hex(trial)],capture_output=True,text=True,timeout=120)
        assert cp.returncode and not dest.exists() and re.fullmatch(
            r'status error ticks=\d+ reads=\d+ returned=\d+ writes=\d+ status=8[12]\n',cp.stderr),cp
        print('PASS',label,'rejected',cp.stderr.strip(),flush=True)
