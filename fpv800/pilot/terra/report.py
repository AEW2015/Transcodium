"""Summarize only verified simulation rows, then compare the candidate core manifest."""
import csv,hashlib,json,statistics as st,sys,math
from pathlib import Path
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
R=HERE/'results'
SIM=HERE/'build/H11'
def load(p):return json.loads(p.read_text())
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def manifest(p):return {name:h for h,name in (row.split()for row in p.read_text().splitlines())}
def source_receipt():
    old=manifest(ROOT/'H/build/map_stretch/inputs.sha256')
    staged=manifest(ROOT/'H/build/map_radio/inputs.sha256')
    core=manifest(SIM/'sources.sha256')
    stage=load(ROOT/'pilot/cad/H/radio/candidate.json')
    assert staged==stage['expected']
    assert old.keys()==staged.keys()
    changed=sorted(k for k,h in old.items()if h!=staged[k])
    assert changed==['inputs/ingress_pair.sv','inputs/last_stream.sv']
    matches={}
    for k,value in core.items():
        if k.startswith('../')or not k.endswith('.sv'):continue
        assert value==staged['inputs/'+k]==sha(ROOT/'H/build/map_radio/inputs'/k)
        matches[k]=value
    assert len(matches)==22
    assert all(sha(ROOT/p)==h for p,h in load(HERE/'provenance.json').items())
    assert all(sha(HERE/p)==h for p,h in manifest(HERE/'filter.sha256').items())
    v=load(R/'filters.json')
    assert v['oracle']==18 and sum(s['n']for s in v['trials'])==270
    print('Measured core files matching H map',len(matches))
    return dict(matched=matches,changes=changed,source=sha(SIM/'sources.sha256'),
             mapped=sha(ROOT/'H/build/map_radio/inputs.sha256'),core=(SIM/'binary.sha256').read_text().split()[0],
             stage=sha(ROOT/'pilot/sol/stage.py'),host=manifest(HERE/'filter.sha256'))
def data(d,ref):
    m=load(d/'encode.json')
    assert sha(d/'frames.csv')==m['csv'] and m['core']==ref['core']
    with (d/'frames.csv').open()as f:frames=list(csv.DictReader(f))
    assert len(frames)==m['pictures'] and m['last_bytes']==len(frames)*487424
    assert all(int(r['target'])==(12496508 if r['aq']=='15'else 640*9216+1152*5728)for r in frames)
    sizes=[int(r['bytes'])for r in frames]
    assert m['stats']['peak_bytes']==max(sizes)
    windows=[sum(sizes[j:j+30])for j in range(len(frames)-29)]
    assert [int(r['rolling_30'])for r in frames[29:]]==windows and all(v<=98000 for v in windows)
    assert [j for j,r in enumerate(frames)if r['key']=='1']==m['key_frames']
    return m,frames
def report(method,n,ref):
    pair=[data(R/f'H11-{method}-{i}-{n}',ref)for i in ('01','02')]
    frames=[r for m,rows in pair for r in rows]
    tasks=[w for m,rows in pair for w in m.get('windows',[])]
    for m,rows in pair:
        base=load(R/f"H11-e-{m['scene']}-{n}"/'encode.json')
        assert m['source']==base['source'] and m['key_frames']==base['key_frames']
        if n==60:
            assert [x['track_ref']for x in m['windows']]==[x['track_ref']for x in base['windows']]
            assert len(m['windows'])==5
    return dict(filter=method,prefix=n,pictures=len(frames),
       **{k:st.mean(float(r[k])for r in frames)for k in ['vmaf','neg','float_ssim']},
       kbps=sum(int(r['bytes'])for r in frames)*.24/len(frames),
       peak_packet=max(int(r['bytes'])for r in frames),above_3250=sum(int(r['bytes'])>3250 for r in frames),
       peak_30=max(int(r['rolling_30'])for r in frames if r['rolling_30']),windows=2*(n-29),
       last_bytes=sum(m['last_bytes']for m,rs in pair),
       codec_ms=st.mean(int(r['codec_cycles']) for r in frames)*.000012,
       MBps=st.mean(int(r['axi_bytes'])for r in frames)*.00003,
       **{k:sum(r[k]for r in tasks) if tasks else None for k in ['track_match','track_ref','track_found']})
if __name__=='__main__':
    assert __debug__
    ref=source_receipt()
    m,rows=data(R/'stress-aq9',ref)
    assert len(rows)==6 and {r['aq']for r in rows}=={'9','15'}
    assert sum(int(r['offset4'])for r in rows)>0
    for scene in ('01','02','stress'):
        m=load(R/f'H11-{scene}.json')
        assert m['core']==ref['core'] and all(r['target']==12496508 for r in m['records'].values())
    data_rows=[report(k,n,ref)for n in (30,60,90)for k in 'ejbd' if all((R/f'H11-{k}-{i}-{n}'/'encode.json').is_file()for i in ('01','02'))]
    with (R/'paired.csv').open('w')as f:
        w=csv.DictWriter(f,fieldnames=data_rows[0]);w.writeheader();w.writerows(data_rows)
    (R/'identity.json').write_text(json.dumps(ref,indent=1)+'\n')
    print((R/'paired.csv').read_text())
