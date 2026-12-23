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
    assert len(code)==18 and [c.execution_count for c in code]==list(range(1,len(code)+1))
    assert all(c.outputs and all(o.output_type!='error' for o in c.outputs) for c in code)
    page=(R/'report.html').read_text()
    assert not re.search(r'<script\b',page,re.I)
    assert len(re.findall(r'<img\b[^>]+data:image/',page))>=5
    from xml.etree import ElementTree
    for stem in ('architecture','radar-F','radar-H','changes','delay'):
        ElementTree.parse(R/(stem+'.svg'))
        for ext in ('.png','.pdf'):assert (R/(stem+ext)).stat().st_size>1000
    assert len(read(R/'receipts.json'))==10
    for f in re.findall('href="([^"]+)"',page):
        if not (f.startswith(('#','http:','https:','data:','mailto:')) or f.startswith('../')):assert (R/f).is_file(),f
    for p in A.rglob('*'):
        if p.is_file():assert p.suffix.lower() not in ('.mp4','.obu','.mkv','.yuv','.ivf','.i420','.y4m'),p
    print('Verified',len(code),'executed cells, embedded charts and compact evidence')
def archive():
    out=A/'FPV800-flight-results.zip'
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
            if p.name.startswith(('interim_','tuneF_')):continue
            if p.suffix in ('.json','.md','.csv','.html','.ipynb','.pdf','.svg','.png'):put(z,p,'results/'+p.name)
        put(z,A/'README.md','README.md')
        put(z,A/'protocol.md','protocol.md')
        for folder in ('astra','astra/ready','sol','sol/vector','terra'):
            p=A/folder/'README.md'
            put(z,p,folder+'/README.md')
        for f in ('astra/verified.json','astra/ready/verified.json','sol/vector/equivalence.json','sol/results/paired.csv','sol/results/scenes.csv','terra/results/summary.csv','terra/results/cdef-latency.csv'):
            put(z,A/f,f)
        for d in sorted((A/'logs').glob('session-*'))+sorted((A.parent/'next/logs').glob('session-price*')):
            if not (d/'trial-receipt.json').exists():continue
            for f in ['trial-receipt.json','rollback-receipt.json','preflight.json','native.json','audit.json']:
                put(z,d/f,'logs/'+d.name+'/'+f)
        for r in read(R/'receipts.json'):
            p=A.parent/'evidence'/('restore-'+r['experiment']+'.log')
            assert sha(p.read_bytes())==r['postcheck']
            put(z,p,'logs/'+r['session']+'/restore.log')
        put(z,A/'logs/build-complete.txt','logs/build-complete.txt')
        for stem in ('final','transit'):
            for r in read(R/(stem+'_sessions.json')):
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
