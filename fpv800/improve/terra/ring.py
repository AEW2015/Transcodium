"""Test in-place raw halo addressing on real 896x512 padded H reconstructions.
Poison each 64-line work-bank stripe immediately on retirement, keeping only
the three original stripes resident. This verifies address/data dependencies
for a future hardware kernel. It does not perform a CDEF pass or re-encode.
"""
import csv,hashlib,json,os,sys,subprocess
from pathlib import Path
import numpy as np
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
sys.path.insert(0,str(ROOT))
from H.verify.check_last import Repack,check128,filehash,FF

WIDTH=896
HEIGHT=512
ROWS=HEIGHT//64
BLOCKS=14*16
PITCH=BLOCKS*272
def plan(row):
    # Row-major patch traversal here is for the independent oracle. The
    # flattened offset is for the real column-major 16-byte word port.
    dy,dx,y,x=np.ogrid[:8,:112,:12,:12]
    x=dx*8+x-2
    y=row*64+dy*8+y-2
    inside=(x>=0)&(x<WIDTH)&(y>=0)&(y<HEIGHT)
    bx=x//16;by=y//16
    morton=(bx&1)+2*(by&1)+2*(bx&2)+4*(by&2)
    block=BLOCKS*((y//64)%3)+16*(x//64)+morton
    off=272*block+(x%16)*16+y%16
    off=np.where(inside,off,0)
    assert np.max(off)<3*PITCH
    # At most two distinct 16-byte columns cover a 12-tall patch column.
    w=np.where(inside,off//16,-1)
    assert np.all((w[:,:,0]>=0)+np.sum((w[:,:,1:]!=w[:,:,:-1])&(w[:,:,1:]>=0),axis=2)<=2)
    return off,inside
PLANS=[plan(row)for row in range(ROWS)]

def inspect(packer):
    raw=packer.records.reshape(ROWS,PITCH).copy()
    original=np.frombuffer(packer.raw,dtype=np.uint8,count=WIDTH*HEIGHT).reshape(HEIGHT,WIDTH)
    padded=np.pad(original.astype(np.uint16),2,constant_values=256)
    expected=np.lib.stride_tricks.sliding_window_view(padded,(12,12))[::8,::8]
    cache=np.zeros((3,PITCH),np.uint8)
    cache[0]=raw[0]
    for row,(off,inside)in enumerate(PLANS):
        if row+1<ROWS:cache[(row+1)%3]=raw[row+1]
        q=cache.ravel()[off].astype(np.uint16)
        q[~inside]=256
        assert np.array_equal(q,expected[row*8:row*8+8])
        # Simulate arbitrary filtered output overwriting the work bank.
        raw[row]^=255
    assert np.array_equal(raw^255,packer.records.reshape(ROWS,PITCH))

def run(d):
    meta=json.loads((d/'encode.json').read_text())
    assert meta['arch']=='H' and meta['timeline']==270
    assert filehash(d/'stream.csv')==meta['trace_sha256'] and filehash(d/'stream.obu')==meta['obu_sha256']
    with (d/'stream.csv').open()as f:rows=list(csv.DictReader(f))
    assert len(rows)==270
    p=Repack(854,480)
    cmd=[FF,'-hide_banner','-nostdin','-v','error','-xerror','-threads','1',
         '-filter_threads','1','-c:v','libdav1d','-f','obu','-i',d/'stream.obu',
         '-fps_mode','passthrough','-pix_fmt','yuv420p','-threads','1','-f','rawvideo','-']
    seen=[];hashes=hashlib.sha256()
    with subprocess.Popen(cmd,stdout=subprocess.PIPE)as proc:
        for j,row in enumerate(rows):
            assert proc.stdout.readinto(p.raw)==len(p.raw)
            hashes.update(bytes.fromhex(p.digest()))
            assert check128(p.records)==row['last_check128']
            if j%9==0 or int(row['key']):
                seen.append(j);inspect(p)
        assert not proc.stdout.read(1) and proc.wait()==0
    return dict(scene=d.name,frames=len(rows),checks=hashes.hexdigest(),sample_indices=seen,
        source_obu=meta['obu_sha256'],source_trace=meta['trace_sha256'],patches=len(seen)*7168,
        ring_bytes=3*PITCH,matched_pixels_including_sentinels=len(seen)*7168*144)
if __name__=='__main__':
    assert __debug__
    reports=[run(Path(d))for d in sys.argv[1:]]
    print(json.dumps(reports))
    dest=HERE/'ring.json'
    if dest.exists():assert json.loads(dest.read_text())==reports
    else:dest.write_text(json.dumps(reports,indent=1))
