"""Validate the results-only deliverable after retiring all generated footage."""
from pathlib import Path
from collections import Counter
import csv,json,sys,zipfile,hashlib
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from duel.retention import MEDIA,OUT,ROOT,HERE,E,archives,read,digest
from duel.common import verify_lock
def main():
    assert __debug__
    doc=read(OUT/'FPV800-duel.executed.ipynb')
    code=[c for c in doc['cells'] if c['cell_type']=='code']
    assert all(c['execution_count'] and all(o['output_type']!='error' for o in c['outputs']) for c in code)
    assert len(code)>=8
    all_sums={}
    for p in ROOT.rglob('*'):
        if p.is_symlink() or not p.is_file():continue
        assert p.suffix.lower() not in MEDIA|{'.webm','.mkv','.avi','.mov','.y4m'},p
        if p.suffix in ('.html','.ipynb'):
            assert b'data:video/' not in p.read_bytes(),p
    for p in archives:
        with zipfile.ZipFile(ROOT/p) as f:
            assert not f.testzip()
            for file in f.namelist():
                assert Path(file).suffix not in MEDIA
                if file.endswith(('.html','.ipynb')):assert b'data:video/' not in f.read(file)
            name,=[i for i in f.namelist() if i.endswith('SHA256SUMS')]
            for line in f.read(name).decode().splitlines():
                h,key=line.split('  ',1)
                assert h==hashlib.sha256(f.read(key)).hexdigest()
        all_sums[p]=digest(ROOT/p)
    for a in 'FH':verify_lock(a)
    rows=read(OUT/'cases.json')
    assert len(rows)==98 and len(set(r['case'] for r in rows))==98
    for r in rows:
        d=E/r['case']
        assert digest(d/'audit.json')==r['audit'] and digest(d/'scores.json')==r['score']
        assert digest(d/'stream.csv')==r['trace'] and digest(d/'encode.json')==r['receipt']
        m=read(d/'encode.json')
        assert m['obu_sha256']==r['stream'] and m['native_sha256']==r['raw']
        if not m['live']:assert len(read(d/'windows.json'))==10
    assert sum(r['packets'] for r in rows)==91020
    manifests={}
    for name in ['prior','inputs','camera','current']:
        p=OUT/('removed-'+name+'.csv')
        with p.open() as f:items=list(csv.DictReader(f))
        assert all(not (ROOT/r['path']).exists() for r in items if r['action']=='remove video')
        manifests[name]=dict(rows=len(items),bytes_removed=sum(int(r['bytes_before'])-int(r['bytes_after']) for r in items))
    src=HERE/'logs/sources-after-cleanup.log'
    assert src.read_bytes()==(HERE/'logs/source-validation.log').read_bytes()
    result=dict(status='PASS',physical_packets=sum(r['packets'] for r in rows),sources_verified=16,
        raw_or_compressed_video_files_retained=0,hardware_cases=len(rows),executed_cells=len(code),manifests=manifests,
        archived_results=all_sums,bytes_removed=sum(v['bytes_removed'] for v in manifests.values()))
    (OUT/'retention.json').write_text(json.dumps(result,indent=2)+'\n')
    with (OUT/'SHA256SUMS').open('w') as out:
        for p in sorted(OUT.iterdir()):
            if p.is_file() and p.name!='SHA256SUMS':print(digest(p),'',p.name,file=out)
    print('PASS',result['physical_packets'],'packets',len(code),'cells',result['bytes_removed'],'bytes removed')
if __name__=='__main__':main()
