"""Source fingerprints and request configuration preflight. No opened board handle."""
import os,sys,json
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT))
import importlib
def check(a,content):
    module=importlib.import_module(a+'.build.paired_capture')
    sha=module.sha
    rec=json.loads((ROOT/a/'results/paired-test.json').read_text())
    assert rec['status']=='PASS'
    assert rec['policy']==sha(ROOT/a/'bench/key_policy.py')
    for name,h in rec['files'].items():
        assert sha(ROOT/name)==h,name
    trials=list(module.trials(False))
    if a in 'FH':trials.extend(module.variants())
    assert len(set(j.target for j in trials))==len(trials)
    assert len(trials)==(18 if a=='J' else 90 if a=='K' else 214 if a in 'FH' else 86)
    if content:module.verify_inputs(trials)
    for w,h in module.mod.SHAPES:
        direct=module.Direct(w,h);src=module.path('01',h,30,30)
        with src.open('rb') as f:raw=f.read(w*h*3//2)
        assert direct.tiler.pack(raw).raw==module.mod.pack(raw,w,h)
    print(a,'ok',len(trials),flush=True)
if __name__=='__main__':
    for a in sys.argv[1]:check(a,'--content' in sys.argv)
