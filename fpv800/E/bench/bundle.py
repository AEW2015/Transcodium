"""Create and verify a portable, view-only hardware report from final evidence."""
from pathlib import Path
import hashlib,json,zipfile
from html.parser import HTMLParser
from urllib.parse import unquote
import os

D=Path(__file__).resolve().parents[1]
R=D/'results'
def sha(data):return hashlib.sha256(data).hexdigest()
def path_in_bundle(p):return p.resolve().relative_to(D).as_posix()

class LocalLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.paths=set()
    def handle_starttag(self,name,attrs):
        for k,v in attrs:
            if k not in ('href','src','poster') or not v or v.startswith(('data:','#','https://','http://')):continue
            p=(R/unquote(v.split('#')[0])).resolve()
            assert p.is_file() and p.is_relative_to(D),str(p)[:160]
            self.paths.add(p)

def main():
    book=R/'FPV800-memory.executed.ipynb'
    page=R/'report.html'
    doc=json.loads(book.read_text())
    codes=[c for c in doc['cells'] if c['cell_type']=='code']
    assert [c['execution_count'] for c in codes]==list(range(1,len(codes)+1))
    assert not any(o['output_type']=='error' for c in codes for o in c['outputs'])
    parser=LocalLinks()
    parser.feed(page.read_text())
    files={page,book,*parser.paths,R/'decision.md',D/'figures/README.md',D/'figures/manifest.json'}
    for folder in [R,D/'figures']:
        for ext in ['png','pdf','svg','csv','json']:
            files.update(folder.glob('*.'+ext))
    files.update(D/'bench/regions'/s for s in ['README.md','analyze.py','test.py'])
    files.update(D/'bench/mv/results/lpddr'/s for s in ['summary.csv','manifest.json','scenes.csv'])
    files.update(D/'bench/mv/results'/s for s in ['summary.csv'])
    files.update(D/'bench'/s for s in ['harvest.sh','book.py','samples.py','bundle.py'])
    files.update(D/'global'/s for s in ['boardC-full-summary.csv','boardC-full.png'])
    files.add(D/'skip/results.json')
    files.add(D/'bench/mv/lpddr.py')
    info="""# AV1 at 800 kb/s on CertusPro-NX

Extract the archive and open results/report.html for the offline report.
The executed notebook, figures, samples and tables are in results.
The hardware diagrams are in figures. Play results/stores-480.mp4 for the
matched 480p comparison. The original hardware packet and trace archive is
results/flight-AV1.zip. The report includes compressed previews.

This is a review copy. README.md describes the original bench checkout.
Links to source trees and bitstreams there require that checkout. To rerun the
notebook and its integrity tests you also need the original evidence, input
videos, models, FPGA toolchain and Python environment. The archive omits
vendor IP, FPGA images, source footage and raw live camera files.

SHA256SUMS covers every other file in this archive.
"""
    target=R/'FPV800-review.zip'
    temp=target.with_suffix('.partial')
    expected={}
    with zipfile.ZipFile(temp,'w',allowZip64=True) as z:
        def add(k,b):
            assert k not in expected
            kind=zipfile.ZIP_STORED if Path(k).suffix in ('.mp4','.zip','.png') else zipfile.ZIP_DEFLATED
            z.writestr(zipfile.ZipInfo(k,date_time=(2026,12,21,0,0,0)),b,compress_type=kind,compresslevel=4)
            expected[k]=sha(b)
        add('OPEN.md',info.encode())
        for p in sorted(files):add(path_in_bundle(p),p.read_bytes())
        add('SHA256SUMS',''.join(f'{v}  {k}\n' for k,v in expected.items()).encode())
    with zipfile.ZipFile(temp) as z:
        assert set(z.namelist())==set(expected)
        for k,digest in expected.items():assert sha(z.read(k))==digest,k
    os.replace(temp,target)
    with target.open('rb') as f:digest=hashlib.file_digest(f,'sha256').hexdigest()
    target.with_suffix('.sha256').write_text(f'{digest}  {target.name}\n')
    print(len(codes),'cells',len(parser.paths),'unique local resources',len(expected),'verified files',target.stat().st_size,'bytes')
if __name__=='__main__':main()
