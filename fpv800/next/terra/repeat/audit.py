"""Read-only consistency checks on retained summaries and original records. Standard library only."""
from pathlib import Path
import csv,json,hashlib,statistics
from collections import Counter
HERE=Path(__file__).resolve().parent
N=HERE.parents[1]
def read(p):return json.loads(p.read_text())
def rows(p):
    with p.open()as f:return list(csv.DictReader(f))
def run():
    assert __debug__
    p=read(HERE/'proof.json')
    assert p['binary']==(HERE/'binary.sha256').read_text().split()[0]
    expected=read(N/'cad/H/mix/candidate.json')['expected']
    for line in (HERE/'inputs.sha256').read_text().splitlines():
        h,k=line.split()
        if k in ('fast.sv','port.hpp','driver.cpp'):continue
        assert h==expected[f'inputs/{k}']==hashlib.sha256((N/'cad/H/mix/rtl'/k).read_bytes()).hexdigest()
    assert p['decoders']==['libdav1d','libaom-av1']
    m=rows(HERE/'sim.csv')
    assert len(m)==p['frames']==66 and sum(r['pictures'] for r in p['runs'])==66
    assert p['checked_last_bytes']==66*1792*272
    for evidence in p['runs']:
        use=[r for r in m if (r['scene'],r['case'])==(evidence['scene'],evidence['case'])]
        assert len(use)==evidence['pictures']
        if len(use)==1:assert use[0]['obu_sha256']==evidence['obu_sha256']
        assert evidence['coded_width']==896 and evidence['coded_height']==512
    for row in m:
        assert int(row['verified'])==int(row['written'])==15232
        assert int(row['prior'])==(15232 if int(row['frame']) else 0)
    taps={r['case']:r for r in rows(HERE/'dispatch.csv') if int(r['block'])==1717}
    for name in ('phase1','one_cycle'):
        q=taps[name]
        assert int(q['target'])==12385011 and (int(q['x']),int(q['y']))==(624,448)
        assert int(q['excess'])==(int(q['actual'])-1)*4096-int(q['target'])
        assert int(q['hint'])==int(q['pressure'])==int(q['excess'])//65536
        print(name,{k:int(q[k]) for k in ('cycle','actual','excess','hint','y_limit','y_nonzero')})
    d=next(r for r in rows(HERE/'delta.csv') if r['case']=='one_cycle' and r['frame']=='0')
    assert int(d['count_cycle'])==1 and int(d['count_target'])==0
    assert all(int(d['first_'+k])==1717 for k in ('cycle','actual','hint','coeff_hash','record'))
    print('Changed cycles, hints, coefficients, records and sample bytes',*(d['count_'+k] for k in ('cycle','hint','coeff_hash','record')),d['changed_samples'])
    for scene in [f'{v:02}'for v in range(1,17)]:
        for j in range(3 if scene=='04' else 1):
            z=[r for r in m if r['scene']==scene and int(r['frame'])==j]
            for k in ('frame_id','tiled_sha256','native_sha256','filtered_sha256'):
                assert len({r[k]for r in z})==1
    for label,name in [('splitH','phase1'),('pilotH','one_cycle')]:
        matched=set()
        for d in sorted((N/'records').glob(label+'-g001c5q15-full/H-480p30/*')):
            assert hashlib.sha256((d/'stream.csv').read_bytes()).hexdigest()==read(d/'verified.json')['stream.csv']
            observed=rows(d/'stream.csv')
            for r in (k for k in m if k['scene']==d.name):
                j=int(r['frame']); obs=observed[j]
                assert obs['frame_id']==r['frame_id']
                yes=obs['bytes']==r['bytes'] and obs['last_check128']==r['check128']
                assert yes==bool(int(r[label+'_match']))
                if d.name=='04' and r['case']==name:assert yes
                if j==0 and yes and r['case']in ('phase0','phase1','phase2'):matched.add(d.name)
        print(label,'observed scene 04 KII reproduced. First keys covered by three model phases',len(matched),'/16')
    b=rows(HERE/'board.csv')
    for u,v in sorted({(r['run1'],r['run2']) for r in b}):
        z=[r for r in b if r['run1']==u and r['run2']==v]
        assert len(z)==16 and sum(int(r['pictures'])for r in z)==14850
        print(u,v,{k:sum(int(r[k]) for r in z)for k in ('keys','changed_keys','after_match','inter_new_diff','after_diff','inter_rejoin','changed_check','changed_length')},'average VMAF delta',round(statistics.mean(float(r['held_vmaf_diff'])for r in z),6))
    print('PASS',p['frames'],'pictures,',p['checked_last_bytes'],'reconstructed bytes checked per decoder')
if __name__=='__main__':run()
