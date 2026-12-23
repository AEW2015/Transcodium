"""Remove only generated media from this study. Keep per-frame results, provenance and user originals."""
from pathlib import Path
from collections import Counter
import csv,sys,json,re,zipfile,os,hashlib,stat
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from duel.common import ROOT,HERE,read,digest,E
assert __debug__ and ROOT==Path.home()/'Transcodium-CertusPro-AV1/fpv800'
OUT=HERE/'results'
NOTE='Video removed after scoring. Measurements and run records are retained.'
MEDIA={'.i420','.obu','.yuv','.mp4','.tiled','.tiles','.ivf'}
archives=['E/results/flight-AV1.zip','E/results/FPV800-review.zip','C/results/On-chip-AV1.zip','reports/FPV-800.zip']
reports=['E/results/report.html','E/results/FPV800-memory.executed.ipynb']
def local(p):
    return p.is_file() and p.resolve()==p and p.is_relative_to(ROOT) and not p.is_symlink()
def selected(mode):
    for p in ROOT.rglob('*'):
        if p.suffix not in MEDIA|{'.last','.env','.bin','.dec','.in'}:continue
        rel=str(p.relative_to(ROOT))
        if not local(p):continue
        if rel.startswith('evidence/duel'):
            if mode=='camera' and p.name=='live.i420':yield p
            if mode=='current' and p.name in ('stream.obu','live.i420'):yield p
        elif rel.startswith('work/'):
            if mode=='inputs' and p.suffix=='.i420':yield p
        elif mode=='inputs' and rel.startswith('duel/lp5/build/'):
            if p.suffix=='.obu' or re.fullmatch(r'\d+\.env(?:\.last)?',p.name):yield p
        elif mode=='prior':
            if rel.startswith('evidence/'):
                if p.suffix in MEDIA or re.fullmatch(r'\d+\.env(?:\.last)?',p.name):yield p
            elif rel.startswith(('reports/','E/results/','C/results/','J/study/results/')):
                if p.suffix in MEDIA:yield p
            elif '/build/' in rel and rel.split('/')[0] in {'A','B','C','D','E','F','G','H','J','K','onchip'}:
                if p.suffix in MEDIA or re.fullmatch(r'\d+\.env(?:\.last)?',p.name):yield p
                elif rel.startswith('J/study/build/runs/') and p.name=='last.bin':yield p
                elif rel.startswith('E/skip/build/') and p.suffix=='.dec':yield p
                elif rel.startswith('B/build/dma') and p.suffix=='.in' and p.stat().st_size==3133440:yield p

def strip(data):
    if b'data:video' not in data:return data
    result=re.sub(rb'<video\b[^>]*>.*?</video>',b'<p>'+NOTE.encode()+b'</p>',data,flags=re.S|re.I)
    assert b'data:video' not in result
    if data.lstrip().startswith(b'{'):assert len(json.loads(result)['cells'])==len(json.loads(data)['cells'])
    return result

def compact(path):
    if path.suffix!='.zip':
        before=path.read_bytes();after=strip(before)
        if before==after:return
        tmp=path.with_suffix(path.suffix+'.compact')
        with tmp.open('xb') as f:f.write(after)
    else:
        tmp=path.with_suffix('.compact')
        with zipfile.ZipFile(path) as src,zipfile.ZipFile(tmp,'x',compression=zipfile.ZIP_DEFLATED,compresslevel=5) as out:
            sums={}
            idx='SHA256SUMS'
            for entry in src.infolist():
                key=entry.filename
                if key.endswith('SHA256SUMS'):
                    idx=key
                    continue
                if Path(key).suffix.lower() in MEDIA or key.endswith('flight-AV1.zip') or key.endswith('RETENTION.txt'):continue
                b=src.read(entry)
                if key.endswith(('.html','.ipynb')):b=strip(b)
                out.writestr(key,b)
                sums[key]=hashlib.sha256(b).hexdigest()
            note=NOTE+'\nThis copy excludes video files and embedded video players. Previous links to recordings refer to the original study.\n'
            out.writestr('RETENTION.txt',note)
            sums['RETENTION.txt']=hashlib.sha256(note.encode()).hexdigest()
            out.writestr(idx,''.join(f'{h}  {k}\n' for k,h in sorted(sums.items())))
        with zipfile.ZipFile(tmp) as check:
            assert check.testzip() is None and not any(Path(x).suffix in MEDIA for x in check.namelist())
            assert len(check.namelist())>=3
    tmp.replace(path)
    if path.name=='FPV800-review.zip':
        path.with_suffix('.sha256').write_text(f'{digest(path)}  {path.name}\n')

def apply(mode,commit):
    selected_files=sorted(selected(mode))
    groups=Counter()
    for p in selected_files:groups[p.suffix]+=p.stat().st_size
    print(mode,len(selected_files),dict(groups),flush=True)
    if not commit:return
    if mode=='inputs':
        assert 'PASS' in (HERE/'logs/verify.log').read_text()
        assert len(list(E.glob('duel*/*/*/audit.json')))==98
        assert len(list((Path.home()/'Videos/certuspro-suite/unique/raw').glob('*.i420')))>=16
    if mode=='camera':
        assert len(selected_files)==2
    if mode=='current':
        assert len(read(OUT/'cases.json'))==98
        assert sum(g['verified'] for g in read(OUT/'protocol.json')['groups'].values())==98
        assert len(read(OUT/'windows.json'))==960
    if mode in ('camera','current'):
        for p in selected_files:
            d=p.parent
            assert (d/'quality.json').is_file() and (d/'audit.json').is_file()
            if p.suffix=='.obu':assert digest(p)==read(d/'encode.json')['obu_sha256']
            else:assert digest(p)==read(d/'score.json')['src_sha256']
    target=OUT/f'removed-{mode}.csv'
    with target.open('x') as log:
        w=csv.writer(log);w.writerow(['path','action','bytes_before','bytes_after','prior_sha256','new_sha256'])
        if mode=='prior':
            for key in reports+archives:
                p=ROOT/key
                if not local(p):continue
                before=p.stat().st_size;original=digest(p)
                compact(p)
                w.writerow([key,'retain results only',before,p.stat().st_size,original,digest(p)])
        for p in selected_files:
            if not local(p):continue
            size=p.stat().st_size
            if p.suffix=='.obu' and (p.parent/'encode.json').is_file():
                meta=read(p.parent/'encode.json')
                sha=meta.get('obu_sha256','')
            elif p.name=='live.i420' and (p.parent/'score.json').is_file():
                sha=read(p.parent/'score.json').get('src_sha256','')
            else:sha=''
            p.unlink()
            w.writerow([str(p.relative_to(ROOT)),'remove video',size,0,sha,''])
    print(target,flush=True)
if __name__=='__main__':
    assert sys.argv[1] in ('prior','inputs','camera','current')
    apply(sys.argv[1],sys.argv[2:]==['--remove-generated-media'])
