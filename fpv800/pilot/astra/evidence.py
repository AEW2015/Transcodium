"""Rebuild the compact calibration tables after the encoded streams have retired."""
from pathlib import Path
import hashlib,json,csv,statistics,sys
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
sys.path.insert(0,str(ROOT))
import numpy as np
from pilot.astra.verify import verify,read,digest
from pilot.astra.settings import PARAMS,CURRENT,TRACK,MOTION
from vision.score import summarize

def write(name,rows):
    with (HERE/name).open('w')as f:
        w=csv.DictWriter(f,fieldnames=rows[0])
        w.writeheader()
        w.writerows(rows)
def source(ids,d):
    assert ids['arch']=='F' and ids['entry']=='g001c5q15k90a' and ids['scene']==d.name
    assert ids['receipt']==digest(d/'verified.json')
    assert ids['src']==read(d/'score.json')['src_sha256'] and ids['obu']==read(d/'encode.json')['obu_sha256']
    for k,h in ids['files'].items():assert digest(ROOT/k)==h
def main():
    if not __debug__:raise RuntimeError('assertions required')
    exact=read(HERE/'exact.json')
    assert exact['params']==list(PARAMS)==[*CURRENT,2,14]
    assert exact['random']['pictures']==37
    for k,h in exact['files'].items():assert digest(ROOT/k)==h
    screen=[];paired=[];motion=[]
    for scene in ('01','02'):
        name='F-g001c5q15k90a-'+scene+'.json'
        d=HERE.parent/'records'/'sweepF-g001c5q15k90a-full'/'F-480p30'/scene
        trial=read(HERE/'train'/name)
        movement=read(HERE/'movement'/name)
        equality=exact['F'+scene]
        assert trial['ids']==movement['ids']==equality['ids']
        assert equality['pictures']==270 and equality['bytes']==166017600
        assert movement['track_params']==list(TRACK)
        source(trial['ids'],d)
        baseline=trial['cases'][0]
        assert baseline['params']==list(CURRENT)
        for row in trial['cases']:
            assert row['ticks']==[9,78,147,216] and row['frames']==44
            assert np.allclose(np.mean(row['windows'],axis=0),[row[k] for k in trial['fields']],atol=1e-8,rtol=0)
            if row['label']=='r2t14':assert row['params']==list(PARAMS)
        screen.append(trial['cases'])
        for item in movement['summary']:
            samples=movement['windows'][item['mode']]
            assert [x['tick']for x in samples]==list(range(0,264,11))
            stats=summarize(samples)
            assert all(item[k]==stats[k]for k in ('track_match','track_ref','track_found','tracking'))
            motion.append(dict(scene=scene,**item))
        if scene=='01':
            verify(d,HERE/'initial'/'paired01.json')
        q=verify(d,HERE/('paired'+scene+'.json'))
        assert q['motion_method']==MOTION and abs(q['mild_fraction']-equality['fraction'])<1e-14
        for method in ('original','copy','current','filter','track'):
            r=q['full'][method]
            tasks=r.get('tasks',{})
            paired.append(dict(scene=scene,method=method,
              **{k:r.get(k)for k in ('ticks','blank','repeats','late','fresh','ms_p95','receiver_p95_ms','d50_vmaf','d50_neg','d50_ssim','psnr_y')},
              **{k:tasks.get(k)for k in ('track_match','track_ref','object_match','object_ref','word_match','word_ref')}))
    rows=[]
    for x,y in zip(*screen,strict=True):
        assert x['label']==y['label'] and x['params']==y['params']
        row=dict(label=x['label'],frames=x['frames']+y['frames'])
        for k in ('vmaf','neg','float_ssim'):
            row[k]=statistics.mean([x[k],y[k]])
            row['delta_'+k]=row[k]-rows[0][k] if rows else 0.
        rows.append(row)
    write('training.csv',rows)
    write('motion.csv',motion)
    write('paired.csv',paired)
    print('PASS',len(rows),'profiles',len(paired),'replay rows',sum(r['track_windows']for r in motion if r['mode']=='plain'),'matched tracking windows')
if __name__=='__main__':main()
