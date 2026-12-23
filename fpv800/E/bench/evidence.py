"""Tie physical results and model samples to exactly the artifacts loaded or simulated."""
from pathlib import Path
import sys,json,hashlib,csv,subprocess
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from E.bench.measurements import table,dump,OUT,jread,E,sha
from collections import Counter
cases=[]
snapshots=[]
sessions=jread(OUT/'sessions.json')
images={x['image']:x for x in sessions}
designs=jread(OUT/'implementation.json')
for x in designs:
    if not x.get('sha256'):continue
    d=ROOT/x['directory']
    assert sha(d/'routed.bit')==x['sha256']
    if x['sha256'] not in images:continue
    for f in ['routed.bit','routed.twr','routed.pad','par.log','drc.log','audit.json']:
        if (d/f).is_file():snapshots.append(dict(arch=x['arch'],path=str((d/f).relative_to(ROOT)),sha256=sha(d/f)))
    for r in sessions:
        if r['image']!=x['sha256']:continue
        assert r['load_verified'] and not r['flash_programmed'] and r['restored']
        assert r['restored_image']=='0058ee7b9bfc811aa6d1dab2d18d9cd085d8281d392f8a3feaf1c09e1df202a9'
        for q in ['trial-receipt.json','rollback-receipt.json','capture.log','audit.json']:
            f=ROOT/r['folder']/q
            if f.exists():snapshots.append(dict(arch=x['arch'],path=str(f.relative_to(ROOT)),sha256=sha(f)))
    m=d.parent/x['map']
    for f in ['inputs.sha256','build.log','certuspro-nx/impl/dual_impl.mrp']:
        snapshots.append(dict(arch=x['arch'],path=str((m/f).relative_to(ROOT)),sha256=sha(m/f)))
    for line in (m/'inputs.sha256').read_text().splitlines():
        expected,name=line.split()
        assert sha(m/name)==expected
        snapshots.append(dict(arch=x['arch'],path=str((m/name).relative_to(ROOT)),sha256=expected))
for q in jread(OUT/'scenes.json')+jread(OUT/'camera-runs.json'):
    a,h,g=q['arch'],q['height'],q['group']
    if a not in 'EFGHJK':continue
    path=E/g/f'{a}-{h}p30'/q['scene']
    m=jread(path/'encode.json')
    assert sha(path/'stream.csv')==m['trace_sha256']
    assert sha(path/'stream.obu')==m['obu_sha256']==q['stream_sha256']
    assert q['reference_pcie_bytes']==0
    if g.startswith('board'):
        assert m['image'] in images
        assert images[m['image']]['arch']==a
        assert m['image'] in [x.get('sha256') for x in designs if x.get('stage')=='SRAM tested']
    else:
        binary=ROOT/((f'E/ddr/matched/build/shared-{a}/obj/Vprobe' if '-shared' in g else 'E/adapter/build/obj/Vprobe') if a in 'GH' else ('J/ddr/build/obj/Vprobe' if a=='K' else 'J/verify/build/obj/Vprobe' if a=='J' else f'{a}/verify/build/obj_dir/Vprobe'))
        assert sha(binary)==m['binary_sha256'],(g,binary)
    cases.append(dict(arch=a,group=g,scene=q['scene'],height=h,path=str(path.relative_to(ROOT)),evidence=q['evidence'],
                      source_sha256=q['src_sha256'],native_sha256=m['native_sha256'],trace_sha256=m['trace_sha256'],
                      stream_sha256=m['obu_sha256'],image=m.get('image'),binary=m.get('binary_sha256'),
                      encoded_meta=sha(path/'encode.json'),score=sha(path/'score.json'),trace=sha(path/'scores.json')))
table('input-manifest',cases)
table('image-manifest',snapshots)
print('Case and build files',len(cases),len(snapshots))
