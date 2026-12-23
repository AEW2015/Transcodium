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
    assert len(code)>=18 and [c.execution_count for c in code]==list(range(1,len(code)+1))
    assert all(c.outputs and all(o.output_type!='error' for o in c.outputs) for c in code)
    page=(R/'report.html').read_text()
    assert not re.search(r'<script\b',page,re.I)
    assert len(re.findall(r'<img\b[^>]+data:image/',page))>=6
    from xml.etree import ElementTree
    for stem in ('architecture','radar-F','radar-H','changes','delay','motion'):
        ElementTree.parse(R/(stem+'.svg'))
        for ext in ('.png','.pdf'):assert (R/(stem+ext)).stat().st_size>1000
    sessions=read(R/'receipts.json')
    assert len(sessions)==9 and sum(r['frames'] for r in sessions)==100800
    assert sum(r['streams'] for r in sessions)==193 and len({r['image'] for r in sessions})==6
    assert all(r['streams']==r['removed_streams'] for r in sessions)
    assert len(read(R/'comparison.json'))==24 and len(read(R/'repeat.json'))==2
    for f in re.findall('href="([^"]+)"',page):
        if not (f.startswith(('#','http:','https:','data:','mailto:')) or f.startswith('../')):assert (R/f).is_file(),f
    for p in A.rglob('*'):
        if p.is_file():assert p.suffix.lower() not in ('.mp4','.obu','.mkv','.yuv','.ivf','.i420','.y4m'),p
    print('Verified',len(code),'executed cells, embedded charts and compact evidence')
def archive():
    out=A/'FPV800-motion-results.zip'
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
            if p.name.startswith(('interim_','tuneF_','fscreen_')):continue
            if p.suffix in ('.json','.md','.csv','.html','.ipynb','.pdf','.svg','.png'):put(z,p,'results/'+p.name)
        put(z,A/'README.md','README.md')
        put(z,R/'selection.txt','results/selection.txt')
        put(z,A/'protocol.md','protocol.md')
        for folder in ('sol','terra','astra'):
            for path in sorted((A/folder).rglob('*')):
                if not path.is_file() or path.suffix.lower() not in ('.csv','.md','.json'):continue
                put(z,path,str(path.relative_to(A)))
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
        for path in ['E/results/profiles.csv','reports/profiles.csv']:
            put(z,A.parent/path,'reference/'+path)
        for name in sorted({r['route'] for s in ('base','final') for r in read(R/(s+'_hardware.json'))}):
            for f in ('audit.json','SHA256SUMS','drc.log'):
                put(z,A.parent/name/f,'reference/'+name+'/'+f)
        for r in read(R/'base_sessions.json'):
            assert r['file'].startswith('../again/records/')
            d=A/r['file']
            for k in [*read(d/'verified.json'),'verified.json']:
                put(z,d/k,'reference/'+r['file'][3:]+'/'+k)
        for name in sorted({r['session'] for r in read(R/'base_sessions.json')}):
            for k in ('trial-receipt.json','rollback-receipt.json'):
                put(z,A.parent/'again/logs'/name/k,'reference/again/logs/'+name+'/'+k)
        included=set()
        for r in read(R/'final_sessions.json')+read(R/'repeat.json'):
            if r['file'] in included:continue
            included.add(r['file'])
            d=A/r['file']
            for k in [*read(d/'verified.json'),'verified.json']:
                put(z,d/k,r['file']+'/'+k)
        checks=''.join(f'{h}  {k}\n' for k,h in sorted(receipts.items()))
        z.writestr('SHA256SUMS',checks)
    with zipfile.ZipFile(tmp) as z:
        assert not z.testzip() and all(sha(z.read(k))==h for k,h in receipts.items())
    tmp.replace(out)
    print(out,len(receipts),out.stat().st_size,sha(out.read_bytes()))
if __name__=='__main__':validate();archive()
