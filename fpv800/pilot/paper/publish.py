"""Verify the paper and collect only the LaTeX source, diagrams and numeric model."""
from pathlib import Path
from hashlib import sha256
import re,subprocess,zipfile,shutil,json,sys
P=Path(__file__).resolve().parent
R=P.parent/'results'
def digest(f):return sha256(f.read_bytes()).hexdigest()
def run(*args,**kw):return subprocess.run(args,text=True,check=True,capture_output=True,**kw).stdout
def check(pdf):
    pages=run('pdftotext','-layout',str(pdf),'-').split('\f')
    if not pages[-1].strip():pages.pop()
    assert len(pages)==16,[(n+1,len(s),s.strip()[:90])for n,s in enumerate(pages)]
    for j,p in enumerate(pages,1):
        assert len(p)>900 and re.search(rf'\b{j:02}\s+/',p),(j,len(p),p.strip()[:125])
        assert '??' not in p and 'TODO' not in p and 'placeholder' not in p
    for phrase in ['94,680','14,850','20.61','40.84','43.52','0.6838','11.979','4.05','1,792']:
        assert phrase in ''.join(pages),phrase
    fonts=run('pdffonts',str(pdf)).splitlines()[2:]
    assert fonts and all(re.search(r'\s+yes\s+(yes|no)\s+(yes|no)\s+\d+\s+\d+\s*$',x) for x in fonts),fonts
    print('Verified',len(pages),'numbered pages and',len(fonts),'embedded fonts')
if __name__=='__main__':
    pdf=P/'Transcodium-FPV800.pdf'
    check(pdf)
    for f in ('functional.pdf','functional-memory.pdf'):
        p=P/'figures'/f
        assert len(run('pdfimages','-list',str(p)).splitlines())==2
        shutil.copyfile(p,R/f)
    shutil.copyfile(pdf,R/pdf.name)
    shutil.copyfile(R/'scaling.html',P/'scaling.html')
    run('sha256sum','--check','--quiet','SHA256SUMS',cwd=P/'scaling')
    out=P.parent/'Transcodium-FPV800-LaTeX.zip'
    paths=[P/s for s in ['README.md','main.tex','tables.py','plots.py','publish.py','build.sh',pdf.name,'scaling.html']]
    for d in ('figures','generated','scaling'):
        paths+=sorted(t for t in (P/d).iterdir() if t.is_file() and t.suffix in ('.tex','.pdf','.csv','.json','.py','.svg','.md',''))
    with zipfile.ZipFile(out.with_suffix('.partial'),'w',compression=zipfile.ZIP_DEFLATED,compresslevel=6) as z:
        checks=[]
        for p in paths:
            k=str(p.relative_to(P))
            assert p.is_file() and p.stat().st_size>0
            z.write(p,k);checks.append(f'{digest(p)}  {k}\n')
        z.writestr('SHA256SUMS',''.join(checks))
    out.with_suffix('.partial').replace(out)
    with zipfile.ZipFile(out) as z:assert not z.testzip()
    print(out,out.stat().st_size,digest(out))
