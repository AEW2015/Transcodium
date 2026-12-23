"""Offline validation of all complete native files and the exact optional hardware trials."""
from pathlib import Path
import importlib,sys
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from sweep import sha,GEOM
done={}
for a in sys.argv[1]:
    c=importlib.import_module(a+'.build.paired_capture')
    all_cases=list(c.trials(True))
    cases=[t for t in all_cases if t.group.endswith('-full')]
    assert len(cases)==(32 if a=='K' else 16) and sum(t.n for t in cases)==14850*(len(cases)//16)
    assert all_cases[-len(cases):]==cases
    for t in cases:
        assert t.native.stat().st_size==GEOM[t.height]*t.height*3//2*t.n
        if t.native not in done:done[t.native]=sha(t.native)
        assert done[t.native]==c.input_record(t)['native_sha256']
    print(a,len(cases),sum(t.n for t in cases),'matched',flush=True)
