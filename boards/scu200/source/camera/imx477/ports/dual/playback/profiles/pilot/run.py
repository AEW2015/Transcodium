"""One AV2-only simulation. Discard the single AV1 format marker before publication."""
import csv, json, os, sys, shutil, subprocess
from pathlib import Path
from hashlib import sha256
from tempfile import TemporaryDirectory
import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
import verify, drone_quant

MODES=['pilot','small_dc','half','neutral','uv136','uv152','trim','detail','balanced']
Y=1920*1080
UV=Y//4

def run(build, inputs, controls, output, name, mode, count):
    if not 1<=count<=30 or mode not in MODES:
        raise ValueError('Need a valid experiment and a 1..30 frame prefix')
    ctl=controls/name
    control=json.loads((ctl/'capture.json').read_text())
    if (control['scene']!=name or control['variant']['profile_select']!='independent_av1_av2'
        or (ctl.with_suffix('.log')).read_text().count('requested=EP applied=EP')!=control['count']):
        raise ValueError('Need the matching paired AV1 Event / AV2 Pilot control')
    old=control['rows']['AV02']
    out=output/name/mode
    out.mkdir(parents=True,exist_ok=False)
    subprocess.run(['sha256sum','--quiet','-c','drone.sha256'],cwd=build,check=True)
    os.environ.update(CAM8_RAM=str(inputs/name/'playback.yuyv'),CAM8_AV1_MODES='E',
                      CAM8_AV2_MODES='P',UV=str(MODES.index(mode)),SIM=str(build/'sim'))
    uv_delta={'uv136':8,'uv152':24,'balanced':24}.get(mode,0)
    if uv_delta:
        import chroma
        chroma.install(uv_delta)
    else:
        drone_quant.install(128,True)
    with TemporaryDirectory(dir=out) as td:
        tmp=Path(td)
        cmd=tmp/'run'
        cmd.write_text('#!/bin/sh\nexec "$SIM" "$@" "+uv=$UV"\n')
        cmd.chmod(0o700)
        cap,t=verify.replay(cmd,inputs/name/'reference.i420',tmp,count,name)
        rows=cap['rows']['AV02']
        for i,(r,m) in enumerate(zip(rows,t,strict=True)):
            if r['raw_sha256']!=old[i]['raw_sha256'] or m['av1_stalls'] or m['av1_tile_bytes']!=1:
                raise ValueError('Wrong input or stub')
            if mode=='pilot' and any(r[k]!=old[i][k] for k in ('packet_sha256','packet_bytes','key')):
                raise ValueError(f'Pair mismatch at {i}')
        verify.check_av2_headers(tmp,verify.PROFILE_DETAIL,rows)
        info=verify.measure(tmp,tmp/'reference.i420',tmp/'AV02.ivf','AV02',count,
                            scene=name,source='AV2-only Verilator, dummy AV1 record',
                            keys=[i for i,r in enumerate(rows) if r['key']],rows=rows)
        ref,dec=[np.fromfile(tmp/x,dtype=np.uint8).reshape(count,Y+2*UV)
                 for x in ('visible.i420','decoded.i420')]
        scores=json.loads((tmp/'scores.json').read_text())['frames']
        result=[]
        for i,(x,y,r,m) in enumerate(zip(ref,dec,rows,t,strict=True)):
            u,v=x[Y:].reshape(2,-1).astype(np.int16)-128
            s,w=y[Y:].reshape(2,-1).astype(np.int16)-128
            err=(u-s).astype(np.int32)**2+(v-w).astype(np.int32)**2
            vivid=np.maximum(abs(u),abs(v))>24
            result.append(dict(scene=name,mode=mode,frame=i,key=int(r['key']),
                packet_bytes=r['packet_bytes'],packet_sha256=r['packet_sha256'],
                y_sha256=sha256(y[:Y]).hexdigest(),vmaf=scores[i]['metrics']['vmaf'],
                uv_sse=int(err.sum()),strong_uv_sse=int(err[vivid].sum()),strong_samples=int(vivid.sum()),
                paired_last_cycles=old[i]['last_cycles'],solo_last_cycles=r['last_cycles'],
                solo_first_cycles=r['first_cycles'],solo_stalls=m['av2_stalls'],
                paired_first_cycles=old[i]['first_cycles'],last_planar=m['last_planar']))
        for file in ['AV02.ivf','scores.json']:
            shutil.copyfile(tmp/file,out/file)
        info.update(mode=mode,base_qindex=128,uv_qindex=128+uv_delta,sim_sha256=verify.file_hash(build/'sim'))
        (out/'info.json').write_text(json.dumps(info,indent=2)+'\n')
        with (out/'frames.csv').open('x',newline='') as f:
            writer=csv.DictWriter(f,fieldnames=list(result[0]),lineterminator='\n')
            writer.writeheader()
            writer.writerows(result)
        print('PASS',name,mode,count,round(info['mbps_at_30fps'],4),round(info['mean_vmaf'],4),flush=True)

if __name__=='__main__':
    run(*[Path(a).resolve() for a in sys.argv[1:5]],*sys.argv[5:7],int(sys.argv[7]))
