"""Bundle measured reports and the local experiment source. No vendor IP, bitstreams or raw camera frames."""
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
from hashlib import sha256
import json
import re

root=Path(__file__).resolve().parent
reports=root/'reports'
assert (reports/'study.html').exists()
manifest=reports/'SHA256SUMS'
items=set()
for sub in ('.','reports','A','B','review','vision','A/experiments'):
    for f in (root/sub).iterdir():
        if f.is_file() and not f.is_symlink() and (f.suffix in ('.cpp','.csv','.py','.sh','.md','.json','.svg','.pdf','.png','.ipynb','.html','.jpg','.mp4','.sv','.svh','.f')):
            items.add(f)
for sub in ('sim','alt','extended','q120','q240','key6','prefilter','board','board-live','board-extended','confirm',*(f'confirm-live{n}' for n in range(1,7))):
    for p in (root/'evidence'/sub).glob('*/*/score.json'):
        for name in ('encode.json','score.json','scores.json','stream.csv','path.json','camera-slots.json'):
            f=p.with_name(name)
            if f.exists(): items.add(f)
items.update((root/'evidence').glob('restore*.log'))
for f in (root/'evidence').glob('session-*/**/*-receipt.json'):
    items.add(f)
for f in (root/'evidence'/'filters').glob('*.json'):items.add(f)
for f in (root/'evidence'/'native').glob('*.json'):items.add(f)
for f in (root/'evidence').glob('protocol*.txt'):
    if 'progress' not in f.name:items.add(f)
manifest.write_text(''.join(f'{sha256(f.read_bytes()).hexdigest()}  {f.relative_to(root)}\n' for f in sorted(items)))
items.add(manifest)
dest=reports/'FPV-800.zip'
with ZipFile(dest,'w',compression=ZIP_DEFLATED,compresslevel=5) as out:
    for f in sorted(items):out.write(f,Path('fpv800')/f.relative_to(root))
with ZipFile(dest) as out:assert not out.testzip()
print(dest,len(items),dest.stat().st_size,sha256(dest.read_bytes()).hexdigest())
