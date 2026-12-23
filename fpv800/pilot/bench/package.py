"""Distribute results, small numerical evidence and receipts with no raw footage or hardware binaries."""
from pathlib import Path
import hashlib,csv,json,zipfile,re,nbformat,os
A=Path(__file__).resolve().parents[1]
R=A/'results'
def read(p):return json.loads(p.read_text())
def sha(b):return hashlib.sha256(b).hexdigest()
def validate():
    assert __debug__
    doc=nbformat.read(R/'CertusPro-800.executed.ipynb',as_version=4)
    nbformat.validate(doc)
    code=[c for c in doc.cells if c.cell_type=='code']
    assert len(code)>=15 and [c.execution_count for c in code]==list(range(1,len(code)+1))
    assert all(c.outputs and all(o.output_type!='error' for o in c.outputs) for c in code)
    page=(R/'report.html').read_text()
    assert not re.search(r'<script\b',page,re.I)
    assert len(re.findall(r'<img\b[^>]+data:image/',page))>=6
    from xml.etree import ElementTree
    for stem in ('utilization','utilization-print','architecture','radar-F','radar-H','changes','delay','flight','architecture-F','architecture-H'):
        ElementTree.parse(R/(stem+'.svg'))
        for ext in ('.png','.pdf'):assert (R/(stem+ext)).stat().st_size>1000
    sessions=read(R/'receipts.json')
    assert {'controlF','controlH','radioF','radioH','sweepF','sweepH','tuneF','tuneH','extraF','extraH'}==set(r['experiment'] for r in sessions)
    assert sum(r['frames'] for r in sessions)==94680
    assert sum(r['frames'] for r in sessions if r['experiment'].startswith(('control','radio')))==4*14850
    assert len({r['image'] for r in sessions})==4
    assert all(r['streams']==r['removed_streams'] for r in sessions)
    assert len(read(R/'capacity.json'))==88 and len(read(R/'final_sessions.json'))==32
    for f in re.findall('href="([^"]+)"',page):
        if not (f.startswith(('#','http:','https:','data:','mailto:')) or f.startswith('../')):assert (R/f).is_file(),f
    for p in A.rglob('*'):
        if p.is_file():assert p.suffix.lower() not in ('.mp4','.obu','.mkv','.yuv','.ivf','.i420','.y4m'),p
    print('Verified',len(code),'executed cells, embedded charts and compact evidence')
def archive():
    out=A/'FPV800-pilot-results.zip'
    tmp=out.with_suffix('.part')
    receipts={}
    def put(z,p,k):
        assert p.is_file() and p.suffix.lower() not in ('.ko','.bit','.udb','.so','.key','.lic')
        data=p.read_bytes()
        assert k not in receipts
        receipts[k]=sha(data)
        z.writestr(k,data)
    with zipfile.ZipFile(tmp,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=6) as z:
        for p in sorted(R.iterdir()):
            if p.name.startswith(('tuneF_','tuneH_','sweepF_','sweepH_','controlF_','controlH_','radioF_','radioH_')):continue
            if p.suffix in ('.json','.md','.csv','.html','.ipynb','.pdf','.svg','.png'):put(z,p,'results/'+p.name)
        put(z,A/'README.md','README.md')
        put(z,A/'protocol.md','protocol.md')
        for folder in ('sol','terra','astra'):
            for path in sorted((A/folder).rglob('*')):
                if not path.is_file() or path.suffix.lower() not in ('.csv','.md','.json'):continue
                put(z,path,str(path.relative_to(A)))
        for path in sorted((A/'paper/scaling').iterdir()):
            if path.is_file() and path.suffix in ('.csv','.md','.pdf'):
                put(z,path,'reference/scaling/'+path.name)
        for line in read(R/'receipts.json'):
            d=A/'logs'/line['session']
            for f in ['trial-receipt.json','rollback-receipt.json','preflight.json','native.json','audit.json']:
                put(z,d/f,'logs/'+d.name+'/'+f)
            p=A.parent/'evidence'/('restore-'+line['experiment']+'.log')
            assert sha(p.read_bytes())==line['postcheck']
            put(z,p,'logs/'+d.name+'/restore.log')
            c=A/'bench'/(line['experiment']+'.json')
            assert sha(c.read_bytes())==line['config']
            put(z,c,'logs/'+d.name+'/experiment.json')
        put(z,A/'logs/build-complete.txt','logs/build-complete.txt')
        put(z,A/'logs/camera.txt','logs/camera.txt')
        for path in ['E/results/profiles.csv','reports/profiles.csv']:
            put(z,A.parent/path,'reference/'+path)
        for name in sorted({r['route'] for s in ('control','final') for r in read(R/(s+'_hardware.json'))}):
            for f in ('audit.json','SHA256SUMS','drc.log'):
                put(z,A.parent/name/f,'reference/'+name+'/'+f)
        items=sum((read(R/(name+'_sessions.json')) for name in ['control','final','tune','sweep','extra']),[])
        assert len(items)==sum(x['streams'] for x in read(R/'receipts.json'))
        assert len(set(x['file'] for x in items))==len(items)
        for r in items:
            d=A/r['file']
            assert sha((d/'verified.json').read_bytes())==r['receipts']
            for k in [*read(d/'verified.json'),'verified.json']:
                assert Path(k).suffix in {'.json','.csv'}
                put(z,d/k,r['file']+'/'+k)
        checks=''.join(f'{h}  {k}\n' for k,h in sorted(receipts.items()))
        z.writestr('SHA256SUMS',checks)
    with zipfile.ZipFile(tmp) as z:
        assert not z.testzip() and all(sha(z.read(k))==h for k,h in receipts.items())
    tmp.replace(out)
    print(out,len(receipts),out.stat().st_size,sha(out.read_bytes()))
if __name__=='__main__':validate();archive()
