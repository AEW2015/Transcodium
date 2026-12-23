"""Bundle reports, local-source changes and measurements without raw video or vendor IP."""
from pathlib import Path
import json,hashlib,zipfile,csv
C=Path(__file__).resolve().parents[1];root=C.parent;D=C/'results';e=root/'evidence'
out=D/'On-chip-AV1.zip'
def digest(f):
    with f.open('rb') as src:return hashlib.file_digest(src,'sha256').hexdigest()
summary=json.loads((D/'summary.json').read_text())
assert len(list(e.glob('confirmC-fast*/*/*/encode.json')))==69
assert len(list(e.glob('boardD*/*/*/encode.json')))==134
assert summary['cases']==210 and len(list(e.glob('boardC*/*/*/encode.json')))==207
files=[p for p in D.iterdir() if p.is_file() and p.name not in ('On-chip-AV1.zip','SHA256SUMS')]
variant=root/'D'
for stem in [C,C/'bench',C/'motion',C/'verify',C/'latency',C/'fast',variant,variant/'bench',
             variant/'fast',variant/'verify',variant/'keys',variant/'results']:
    files += [p for p in stem.iterdir() if p.suffix in ('.md','.py','.sv','.svh','.cpp','.c','.sh','.csv','.json') and p.is_file()]
for f in ['board_run.py','direct_camera.py','sweep.py','totals.py','score.py','vision/score.py','review/audit.py','review/last.py','review/endpoints.py','review/protocol.py','B/README.md','B/ingress.svh','B/fast_submit.py','B/stage.py','B/lpc7b.py','B/camera_prep.py','B/fpv_last.sv','B/encode.py','B/sources.f','onchip/top.sv']:
    files.append(root/f)
files+=list((root/'B').glob('*.cpp'))+list((root/'B').glob('*.c'))
for d in sorted([*e.glob('boardC*/*/*'),*e.glob('confirmC-ram*/*/*'),*e.glob('confirmC-fast*/*/*'),*e.glob('boardD*/*/*')]):
    if not d.is_dir():continue
    for name in ['encode.json','stream.csv','scores.json','score.json','camera-slots.json','loss.json']:
        if (d/name).is_file():files.append(d/name)
    # Preserve the exact coded camera packets and matched C and D streams locally.
    # The full-length elementary streams stay next to the acquisition logs.
    if d.parents[1].name!='boardC-full':files.append(d/'stream.obu')
assert len(files)==len(set(files)) and all(f.is_file() for f in files)
for a in ['C','D']:
    files.extend(root/a/'build'/name for name in ('paired_capture.py','paired_submit.py','paired_session.sh','paired_test.py'))
assert len(files)==len(set(files)) and all(f.is_file() for f in files)
files.extend(root/'reports'/n for n in ('profiles.json','implementation.csv','camera.csv','architecture.png','architecture.pdf','fpga-quality.png','fpga-delivery.png'))
assert len(files)==len(set(files)) and all(f.is_file() for f in files)
files.sort()
manifest=D/'SHA256SUMS'
manifest.write_text(''.join(f'{digest(f)}  {f.relative_to(root)}\n' for f in files))
files.append(manifest)
with zipfile.ZipFile(out,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=5) as z:
    for f in files:
        method=zipfile.ZIP_STORED if f.suffix in ('.mp4','.jpg','.png','.obu') else zipfile.ZIP_DEFLATED
        z.write(f,f.relative_to(root),compress_type=method)
with zipfile.ZipFile(out) as z:
    assert z.testzip() is None and len(z.namelist())==len(files)
print('Verified',len(files),'files,',out.stat().st_size,'bytes')
print(digest(out),out.name)
