"""Check final receipts, figures, notebook execution and retention. Bundle results only."""
from shared import *
import nbformat as nb
import re,zipfile
from xml.etree import ElementTree as ET
assert __debug__

def report():
    keep=set()
    for name in ('decision.md','CertusPro-800.executed.ipynb','report.html'):
        keep.add(OUT/name)
    book=nb.read(OUT/'CertusPro-800.executed.ipynb',as_version=4)
    nb.validate(book)
    cells=[c for c in book.cells if c.cell_type=='code']
    assert [c.execution_count for c in cells]==list(range(1,len(cells)+1))
    assert all(c.outputs and all(o.output_type!='error' for o in c.outputs) for c in cells)
    html=(OUT/'report.html').read_text()
    assert html.count('data:image/png;base64,')>=5 and not re.search(r'<script\b',html,re.I)
    for name in ('architecture','radar-F','radar-H','changes','delay'):
        for ext in ('.png','.svg','.pdf'):
            path=OUT/(name+ext)
            assert path.stat().st_size>1024
            if ext=='.svg':ET.parse(path)
            keep.add(path)
    attempts={};used=set();count=0
    for label in ('pressure','balance','unguarded','whole','wholeH','loaded','base','final'):
        for r in read(OUT/(label+'_sessions.json')):
            assert r['file'] not in used
            used.add(r['file'])
            folder=N/r['file']
            session=N/'logs'/r['session']
            m=read(folder/'encode.json')
            assert digest(folder/'verified.json')==r['receipts']
            assert set(p.suffix for p in folder.iterdir())<={'.json','.csv'}
            attempt=attempts.setdefault(r['session'],dict(session=r['session'],memory=r['arch'],experiment=m['experiment'],image=m['image'],frames=0))
            assert attempt['image']==m['image']
            attempt['frames']+=r['frames']
            count+=r['frames']
            for tag in ('trial','rollback'):
                p=session/(tag+'-receipt.json')
                receipt=read(p)
                assert receipt['load_verified'] and not receipt['flash_programmed'] and receipt['exit']==0
                assert receipt['part']=='LFCPNX-100' and receipt['port']=='1-1'
                assert receipt['sha256']==(m['image'] if tag=='trial' else '0058ee7b9bfc811aa6d1dab2d18d9cd085d8281d392f8a3feaf1c09e1df202a9')
                attempt[tag+'_time']=receipt['end']
                attempt[tag+'_receipt']=digest(p)
        keep.update(OUT.glob(label+'_*.csv'))
    for arch in 'FH':
        for exp in ('equal','pilot','balance'):
            proof=(ROOT/'evidence'/('restore-'+exp+arch+'.log')).read_text()
            assert all(s in proof for s in ('lpc7.ko: OK','8.0 GT/s PCIe','JTAG_MATCH 1-1','DONE=True BUSY=False FAIL=False'))
    for r in read(OUT/'final_camera.json'):
        assert r['peak_completed_second']<=100000 and r['peak_payload_second']<=100000
        assert r['fail_30']==0 and r['split_count']==0
    for r in read(OUT/'final_hardware.json'):
        d=ROOT/r['route']
        assert digest(d/'drc.log')==r['drc']
        assert all(r[x]>0 for x in ('setup_hot_ns','setup_cold_ns','hold_cold_ns'))
    for base in (N/'records',TMP):
        assert not any(p.suffix.lower() in {'.obu','.i420','.ivf','.mkv','.yuv','.mp4','.tiled'} for p in base.rglob('*'))
    table=OUT/'receipts.csv'
    with table.open('w') as f:
        w=csv.DictWriter(f,fieldnames=list(next(iter(attempts.values()))))
        w.writeheader();w.writerows(sorted(attempts.values(),key=lambda a:a['trial_time']))
    for name in ('receipts','repeat','routes','release','delay'):
        keep.add(OUT/(name+'.csv'))
    for target in re.findall(r'<a\s+[^>]*href="([^"]+)"',html):
        if not target.startswith(('#','https://')):assert OUT/target in keep,target
    sums=OUT/'SHA256SUMS'
    sums.write_text(''.join(digest(p)+'  '+p.name+'\n' for p in sorted(keep)))
    keep.add(sums)
    bundle=N/'FPV800-hardware-results.zip'
    with zipfile.ZipFile(bundle,'w',zipfile.ZIP_DEFLATED,compresslevel=7) as z:
        for p in sorted(keep):z.write(p,p.name)
    with zipfile.ZipFile(bundle) as z:
        assert z.testzip() is None
    print('PASS',len(cells),'executed cells,',len(attempts),'SRAM sessions,',count,'retained picture records,',len(keep),'files in',bundle.name)
if __name__=='__main__':report()
