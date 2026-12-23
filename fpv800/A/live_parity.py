"""Replay the exact selected native pictures of an A camera capture in RTL."""
import csv, hashlib, json, os, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
import cv2
import numpy as np
from encode import encode,here
from board import SHAPES

cv2.setNumThreads(1)
def sha(data):
    return hashlib.sha256(data).hexdigest()

def native(frame,w,h):
    if h==1080: return frame
    out=bytearray()
    for divisor,off in [(1,0),(2,2073600),(2,2592000)]:
        raw=np.frombuffer(frame,dtype=np.uint8,count=2073600//divisor**2,offset=off)
        plane=raw.reshape(1080//divisor,1920//divisor)
        out.extend(cv2.resize(plane,(w//divisor,h//divisor),interpolation=cv2.INTER_AREA).tobytes())
    return out

def replay(prefix,w,h):
    encode(prefix.with_suffix('.i420'),w,h,30,prefix)
    with prefix.with_suffix('.csv').open() as f: sizes=[int(x['bytes']) for x in csv.DictReader(f)]
    return prefix.with_suffix('.obu').read_bytes(),sizes

def verify(w,h,group,executor):
    folder=here.parent/'evidence'/group/f'A-{h}p30'/'cam'
    m=json.loads((folder/'encode.json').read_text())
    if not m['live'] or m['image']!=sha((here/'build/route/routed.bit').read_bytes()):
        raise ValueError('wrong capture')
    selected=m['source_frames']
    with (folder/'stream.csv').open() as f:
        trace=list(csv.DictReader(f))
    with TemporaryDirectory(dir=here/'build') as temp:
        tasks=[]
        digest=hashlib.sha256()
        with (folder/'live.i420').open('rb') as f:
            assert os.fstat(f.fileno()).st_size==m['timeline']*3110400
            for first in range(0,len(selected),12):
                prefix=Path(temp)/str(first)
                with prefix.with_suffix('.i420').open('wb') as out:
                    for j in range(first,min(first+12,len(selected))):
                        idx=selected[j]
                        assert m['capture']['raw'][idx]['frame_id']==int(trace[j]['camera_id'])
                        f.seek(idx*3110400)
                        raw=native(f.read(3110400),w,h)
                        digest.update(raw)
                        out.write(raw)
                tasks.append(executor.submit(replay,prefix,w,h))
        assert digest.hexdigest()==m['native_sha256']
        result=[t.result() for t in tasks]
        data=b''.join(out for out,_ in result)
        assert data==(folder/'stream.obu').read_bytes() and sha(data)==m['obu_sha256']
        assert [n for _,sizes in result for n in sizes]==[int(r['bytes']) for r in trace]
        return dict(w=w,h=h,timeline=m['timeline'],matches=len(trace),native_sha256=digest.hexdigest(),
                    obu_sha256=sha(data),capture_sha256=sha((folder/'encode.json').read_bytes()))

def main(group):
    proof=dict(group=group,bitstream_sha256=sha((here/'build/route/routed.bit').read_bytes()),
               model_sha256=sha((here/'build/obj_dir/Vfpv_a').read_bytes()),clips=[])
    with ThreadPoolExecutor(max_workers=2) as executor:
        for w,h in SHAPES:
            row=verify(w,h,group,executor)
            proof['clips'].append(row)
            print('PASS',row,flush=True)
            (here/'experiments/live-parity.json').write_text(json.dumps(proof,indent=2)+'\n')
if __name__=='__main__':
    main(sys.argv[1] if len(sys.argv)>1 else 'board-live')
