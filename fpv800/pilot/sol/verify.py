"""Check the signed source lineage and regenerate the selected on-chip radio profile in private copies."""
from pathlib import Path
from hashlib import sha256
from tempfile import TemporaryDirectory
import json,shutil
from stage import stage
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
def sha(p):
    return sha256(p.read_bytes()).hexdigest()
def inspect():
    out={}
    for a in 'FH':
        old=ROOT/a/'build/map_stretch'
        expected=ROOT/f'pilot/cad/{a}/radio/candidate.json'
        data=json.loads(expected.read_text())
        base=json.loads((ROOT/f'improve/cad/{a}/stretch/candidate.json').read_text())
        assert data['baseline']==sha(old/'inputs.sha256')
        changes={k for k,h in data['expected'].items() if h!=base['expected'][k]}
        assert changes=={'inputs/ingress_pair.sv','inputs/last_stream.sv'}
        with TemporaryDirectory(dir=HERE/'build') as d:
            for name in changes:shutil.copyfile(old/name,Path(d)/Path(name).name)
            regenerated=stage(d)
            assert all(data['expected']['inputs/'+f]==h for f,h in regenerated.items())
        out[a]=dict(candidate=sha(expected),baseline=data['baseline'],changes=regenerated)
    files={}
    for l in (HERE/'build/F11/sources.sha256').read_text().splitlines():
        h,name=l.split()
        if not name.endswith('.sv') or name in ('SP512K.sv','../core.sv'):continue
        p='inputs/'+name
        expected=ROOT/'pilot/cad/F/radio/candidate.json'
        assert json.loads(expected.read_text())['expected'][p]==h
        files[p]=h
    out['direct_sources']=files
    paths=['pilot/sol/stage.py','pilot/sol/prepare.py','pilot/sol/adaptive.py','pilot/sol/measure.py',
        'improve/sol/core.sv','improve/sol/driver.cpp','pilot/sol/track.py','pilot/sol/paired.py','pilot/sol/probe.py',
        'pilot/sol/equivalence.py','pilot/sol/verify.py','pilot/sol/stress.py','pilot/sol/build.sh','pilot/sol/run.sh','B/encode.py','F/bench/key_policy.py','F/verify/check_last.py',
        'vision/score.py','again/terra/receiver.py','again/terra/post.so','improve/terra/settings.py','duel/sol/detail.so',
        'again/sol/vector/filter-avx2.so','pilot/sol/build/F11/sources.sha256','pilot/sol/build/F11/binary.sha256']
    out['files']={k:sha(ROOT/k) for k in paths}
    (HERE/'results/provenance.json').write_text(json.dumps(out,indent=2)+'\n')
    print(len(files),'direct sources matched')
if __name__=='__main__':inspect()
