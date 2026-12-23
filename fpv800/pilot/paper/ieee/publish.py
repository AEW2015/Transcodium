"""Prepare the IEEE report and its independent source archive."""
import hashlib,json,math,re,subprocess,shutil,zipfile
from xml.etree import ElementTree as ET
from pathlib import Path
P=Path(__file__).resolve().parent
A=P.parents[1]
R=A/'results'
F=P.parent/'figures'
G=P.parent/'generated'
PDF='Transcodium-FPV800-IEEE.pdf'
def capture(*cmd):
    return subprocess.check_output(cmd,text=True)
def validate(pdf):
    meta=capture('pdfinfo',pdf)
    assert '612 x 792 pts (letter)' in meta
    text=capture('pdftotext','-layout',pdf,'-')
    pages=[s for s in text.split('\f') if s.strip()]
    assert len(pages)==7 and min(map(len,pages))>3300
    assert all(t in text for t in ('94,680','34,013','46,032','20.61','20.62','43.52','4.05','Washington Coast','0.6838','40.84','41.62','12,019'))
    assert '??' not in text and 'TODO' not in text
    assert len(re.findall(r'\bTABLE [IVX]+\b',text))==11
    assert len(re.findall(r'^\s*Fig\. \d+\.',text,re.M))==3
    fonts=capture('pdffonts',pdf).splitlines()[2:]
    assert fonts and all(re.search(r'\s+yes\s+(yes|no)\s+(yes|no)\s+\d+\s+\d+\s*$',s) and 'Type 3' not in s for s in fonts)
    assert len(capture('pdfimages','-list',pdf).splitlines())==2
    print('IEEEtran conference paper verified.',len(pages),'US Letter pages, 11 tables, 3 vector figures,',len(fonts),'embedded fonts.')
    return text
def validate_diagrams():
    m=json.loads((F/'utilization.json').read_text())
    for r in json.loads((R/'final_hardware.json').read_text()):
        a=m[r['arch']]
        assert a['route']==r['route'] and a['use']==[int(r[k]) for k in ['LUT4','FF','EBR','LRAM']]
        assert a['use']==[sum(v) for v in zip(*a['blocks'].values())]
    for stem in ('utilization','utilization-print'):
        root=ET.parse(F/(stem+'.svg'))
        groups=root.findall('.//{*}g[@data-luts]')
        assert len(groups)==15
        total={'F':0,'H':0}
        for group in groups:
            rect=group.find('{*}rect')
            ar=float(rect.get('width'))*float(rect.get('height'))
            v=int(group.get('data-luts'))
            assert math.isclose(ar/v,2.75,rel_tol=1e-12)
            a,b=group.get('id').split('-')
            assert v==m[a]['blocks'][b][0]+(m[a]['blocks']['control'][0] if b=='source' else 0)
            total[a]+=v
        assert total=={a:r['use'][0] for a,r in m.items()}
        assert len(capture('pdfimages','-list',F/(stem+'.pdf')).splitlines())==2
    print('Verified all 15 block areas in both editions against the hardware records.')
def publish():
    validate(P/PDF)
    validate_diagrams()
    shutil.copy2(P/PDF,R/PDF)
    for f in F.glob('utilization*'):
        if f.suffix in ('.json','.pdf','.png','.svg'):shutil.copy2(f,R/f.name)
    out=A/'Transcodium-FPV800-IEEE-LaTeX.zip'
    files={f:P/f for f in ['main.tex','build.sh','README.md',PDF]}
    for f in ['keys.pdf','queue.pdf','functional.pdf','functional-memory.pdf','utilization.json',
              'utilization.pdf','utilization.svg','utilization-print.pdf','utilization-print.svg']:
        files['figures/'+f]=F/f
    for name in sorted(set(re.findall(r'\\rows\{([a-z]+)\}',(P/'main.tex').read_text()))):
        files['generated/'+name+'.tex']=G/(name+'.tex')
    for f in [F/'usage.py',F/'proportional.py',P/'clips.py',P.parent/'plots.py',P.parent/'tables.py',P/'publish.py']:
        files['workspace-scripts/'+str(f.relative_to(P.parent))]=f
    lines=[]
    with zipfile.ZipFile(out.with_suffix('.partial'),'w',compression=zipfile.ZIP_DEFLATED,compresslevel=6) as z:
        for k,f in sorted(files.items()):
            raw=f.read_bytes()
            assert raw
            lines.append(f'{hashlib.sha256(raw).hexdigest()}  {k}\n')
            z.writestr(k,raw)
        z.writestr('SHA256SUMS',''.join(lines))
    with zipfile.ZipFile(out.with_suffix('.partial')) as z:assert not z.testzip()
    out.with_suffix('.partial').replace(out)
    print(out,out.stat().st_size)
if __name__=='__main__': publish()

