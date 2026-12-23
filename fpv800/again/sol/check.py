"""Cross-check F/H static source identity, then compare actual packet and LAST hashes."""
import json
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
from stage import stage,ROOT,MODES
HERE=Path(__file__).resolve().parent
def probe(m):
    with TemporaryDirectory(dir=HERE/'build') as d:
        p=Path(d)/'last_stream.sv'
        source=[]
        for arch in ('F','H'):
            p.write_bytes((ROOT/f'next/cad/{arch}/mix/rtl/last_stream.sv').read_bytes())
            stage(d,m)
            source.append(sha256(p.read_bytes()).hexdigest())
        assert source[0]==source[1]
    return source[0]
if __name__=='__main__':
    m=int(sys.argv[1])
    h=probe(m)
    if '--sources' not in sys.argv:
        stage_dir=HERE/f'build/{m}'
        stamps={f:h for h,f in (line.split() for line in (stage_dir/'sources.sha256').read_text().splitlines())}
        assert h==stamps['last_stream.sv']
        for f in ('core.sv','driver.cpp'):
            assert sha256((HERE/f).read_bytes()).hexdigest()==stamps['../'+f]
        for f,stamp in stamps.items():
            p=stage_dir/'rtl'/f
            if p.exists():assert sha256(p.read_bytes()).hexdigest()==stamp,f
        # Check the parent's actual CAD input manifests, if present. H has
        # its own reference path. It shares every file on the coding lane.
        for arch in ('F','H'):
            d=ROOT/f'again/cad/{arch}/view'
            if m!=6 or not (d/'candidate.json').exists():continue
            config=json.loads((d/'candidate.json').read_text())
            assert config['arch']==arch and config['padding']==m
            files=[f for f in stamps if f.endswith('.sv') and not f.startswith('../') and f!='ingress_pair.sv']
            for f in files:
                if f=='SP512K.sv' or (arch=='H' and f in ('last_ram.sv','motion_last.sv')):continue
                stamp=stamps[f]
                assert config['expected']['inputs/'+f]==sha256((d/'rtl'/f).read_bytes()).hexdigest()==stamp,f
            print('CAD manifest',arch,'PASS')
        for scene in ('01','02'):
            a,b=[json.loads((HERE/f'results/{v}-p{m}c5-30/{scene}/encode.json').read_text()) for v in [m,'sweep']]
            for key in ('native_sha256','conditioned_sha256','obu_sha256','decoded_sha256','frame_record_hashes_sha256','csv','stats'):
                assert a[key]==b[key],(key,scene)
        print('PASS static vs sweep',m)
