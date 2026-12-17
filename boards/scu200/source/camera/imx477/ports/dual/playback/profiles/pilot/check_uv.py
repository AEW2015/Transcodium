"""Verify every visible UV sample against block DC arithmetic for the two new offsets."""
from pathlib import Path
import json, subprocess, sys
from tempfile import TemporaryDirectory
import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
import verify
from summary import SCENES
from av2_benchmark import RAW_BYTES, decoder, file_hash

def check(path,ref,step):
    info=json.loads((path/'info.json').read_text())
    ivf=path/'AV02.ivf'
    if file_hash(ivf)!=info['ivf_sha256'] or file_hash(decoder())!=info['decoder_sha256']:
        raise ValueError('Wrong stream or AVM binary')
    with TemporaryDirectory() as tmp:
        raw=Path(tmp)/'decode.i420'
        subprocess.run([decoder(),'--i420','--output-bit-depth=8','-o',raw,ivf],check=True)
        if file_hash(raw)!=info['decoded_visible_sha256']:
            raise ValueError('Wrong reconstruction')
        d=np.fromfile(raw,np.uint8).reshape(info['frames'],-1)[:,1920*1080:].reshape(-1,2,540,960)
    # Validate the local prediction identity at every node of the causal
    # graph using decoded neighbors. These excerpts have single inters.
    anchor=None
    for i,uv in enumerate(d):
        dc=uv[:,::8,::8].astype(np.int32)
        key=i in info['key_indices']
        if key:
            pred=np.full_like(dc,128)
            pred[:,1:,0]=dc[:,:-1,0]
            pred[:,0,1:]=dc[:,0,:-1]
            pred[:,1:,1:]=(dc[:,1:,:-1]+dc[:,:-1,1:]+1)//2
            anchor=dc
        else:
            if i-1 not in info['key_indices']:
                raise ValueError('Expected inter directly after key')
            pred=anchor
        diff=ref[i]-pred
        level=np.sign(diff)*((abs(diff)*64+step//2)//step)
        if not key:
            level[abs(diff)<=3]=0
        value=(pred+(level*step+32)//64).clip(0,255)
        actual=value.repeat(8,1)[:,:540].repeat(8,2)
        if not np.array_equal(actual,uv):
            raise ValueError((path,i,int((actual!=uv).sum())))
    return d.size

def main(build,inputs,runs):
    total=0
    for scene in SCENES:
        src=(build/'inputs' if scene=='freestyle-peak' else inputs)/scene/'reference.i420'
        pic=np.fromfile(src,np.uint8,count=8*RAW_BYTES).reshape(8,-1)
        uv=pic[:,1920*1088:].reshape(8,2,68,8,120,8)
        ref=((uv.sum((3,5),dtype=np.int32)+32)//64)
        for mode,step in [('uv136',248),('uv152',392),('balanced',392)]:
            count=check(runs/scene/mode,ref,step)
            print('PASS',scene,mode,count,flush=True)
            total+=count
    print('Verified UV samples',total)

if __name__=='__main__':
    main(*map(Path,sys.argv[1:]))
