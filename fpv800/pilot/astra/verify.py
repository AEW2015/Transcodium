"""Verify archived deadline, provenance and task accounting without any media."""
import argparse,csv,hashlib,json,sys
from pathlib import Path
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
sys.path.insert(0,str(ROOT))
from pilot.astra.trace import validate,verify_queues
from pilot.astra.settings import PARAMS,CURRENT,MOTION,TRACK
from vision.score import summarize
import numpy as np

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()
def read(file):
    return json.loads(file.read_bytes())

def verify(d,file=None):
    if not __debug__:raise RuntimeError('assertions required')
    receipt=read(d/'verified.json')
    for k,h in receipt.items():assert digest(d/k)==h
    if file is None:
        assert 'receiver.json' in receipt
        file=d/'receiver.json'
    meta,raw,t=[read(d/(name+'.json'))for name in ('encode','score','scores')]
    rx=read(file)
    rows=list(csv.DictReader((d/'stream.csv').read_text().splitlines()))
    assert meta['arch']==rx['arch'] and meta['entry']==rx['entry'] and meta['scene']==rx['scene']
    assert meta['obu_sha256']==rx['obu_sha256']==raw['stream_sha256']==read(d/'quality.json')['stream.obu']
    assert raw['src_sha256']==rx['source_sha256'] and meta['trace_sha256']==digest(d/'stream.csv')
    assert rx['av1_bps']==784000 and rx['timeline']==meta['timeline']==len(t['d50_source'])
    assert len(t['bytes'])==rx['picture_count'] and sum(t['bytes'])==rx['total_av1_bytes']
    assert list(PARAMS)==rx['params'] and list(CURRENT)==rx['current_params']
    assert set(rx['source_receipts'])=={'encode.json','stream.csv','scores.json'}
    for k,h in rx['source_receipts'].items():assert h==receipt[k]
    for k,h in rx['identities'].items():
        p=ROOT/k
        if file.resolve()==HERE/'initial/paired01.json' and p==HERE/'score.py':p=HERE/'initial/score.py'
        assert h==digest(p)
    stamps=validate(meta,t,rows)
    verify_queues(rx,t,stamps)
    assert 0<=rx['mild_fraction']<=1
    for part,lo in [('full',0),('holdout',540)]:
        if meta['live'] and lo or meta['timeline']<=lo:continue
        for k in ['d50_vmaf','d50_neg','d50_ssim']:
            assert abs(np.mean(t[k][lo:])-rx[part]['original'][k])<1e-8
    if 'track' in rx['elapsed_ns']:
        assert all(rx[k]==v for k,v in read(HERE/'frozen.json').items())
        assert list(TRACK)==rx['track_params'] and rx['motion_method']==MOTION
        win=rx['windows']; costs=rx['motion_elapsed_ns']
        assert set(win)=={'track','motion','current','filter','copy'}
        for a,b,tm in zip(win['track'],win['motion'],costs,strict=True):
            assert a['tick']==b['tick']==tm['tick']
            assert a['track_found']==b['track_found'] and a['track_ref']==b['track_ref']
            for m in ['plain','motion']:
                v=tm[m]
                assert v['corners_ns']>0 and len(v['step_ns'])==len(v['used'])==10
                assert all(x+y==z and z>0 for x,y,z in zip(v['coarse_ns'],v['lk_ns'],v['step_ns'],strict=True))
            assert not any(tm['plain']['used'])
        for method,windows in win.items():
            for a,b in zip(win['copy'],windows,strict=True):
                assert a['tick']==b['tick'] and a['source_sha256']==b['source_sha256'] and a['track_ref']==b['track_ref']
                if method in ('current','filter'):assert a['word_ref']==b['word_ref'] and a['object_ref']==b['object_ref']
                assert 0<=b['track_match']<=b['track_found']<=b['track_ref']
            for part,lo in [('full',0),('holdout',540)]:
                if part not in rx:continue
                target=rx[part]['motion_tasks'] if method=='motion'else rx[part][method]['tasks']
                assert target==summarize([q for q in windows if q['tick']>=lo])
    return rx

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('records',type=Path,nargs='+')
    p.add_argument('--external',type=Path,help='an independent training replay on one record')
    x=p.parse_args()
    assert x.external is None or len(x.records)==1
    for d in x.records:
        rx=verify(d,x.external)
        print('PASS',d,rx['picture_count'],rx['full']['delta_vs_current'])
