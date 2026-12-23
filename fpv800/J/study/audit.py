"""Verify the stored study artifacts and collect duration-weighted scores."""
import csv
import json
from hashlib import sha256
import math
from pathlib import Path
from statistics import mean
import struct
import subprocess
import sys
from prepare import HERE, BUILD, ROOT, N, START, LAST, NATIVE, SIM, W, H, sha, require
sys.path.insert(0,str(ROOT))
from B.encode import packet

RESULTS=HERE/'results'
FIELDS=('vmaf','ssim','native_vmaf','native_ssim')

def check_sources():
    for folder,name in [(BUILD/'rtl','sources'),(HERE,'driver'),(HERE,'binary')]:
        subprocess.run(['sha256sum','--check','--quiet',BUILD/f'{name}.sha256'],cwd=folder,check=True)
    base=HERE.parent/'build/map'
    mapped={path:digest for digest,path in (s.split() for s in (base/'inputs.sha256').read_text().splitlines())}
    files=(BUILD/'rtl/core.f').read_text().splitlines()
    require(len(files)==18 and files[-1]=='pilot_scaler.sv','wrong compilation unit list')
    for name in files[:-1]:
        path='inputs/'+name
        require(mapped[path]==sha(base/path)==sha(BUILD/'rtl'/name),name)
    return len(files)-1

def check(scene):
    out=RESULTS/scene
    d=BUILD/'runs'/scene
    stats=json.loads((out/'stats.json').read_text())
    for tag,path in [('stream',out/'stream.obu'),('trace',out/'stream.csv'),
                     ('last',d/'last.bin'),('native',d/'native.i420'),('binary',SIM)]:
        require(sha(path)==stats[tag+'_sha256'],f'{scene} {tag} hash mismatch')
    require((d/'native.i420').stat().st_size==N*NATIVE,'source length')
    with (out/'stream.csv').open() as f:
        rows=list(csv.DictReader(f))
    require(len(rows)==N==stats['frames'],'wrong picture count')
    sizes=[]
    with (d/'tiles.bin').open('rb') as tiles,(d/'last.bin').open('rb') as refs,(out/'stream.obu').open('rb') as packets:
        for i,r in enumerate(rows):
            n,t,first,key,read,written=struct.unpack('<6I',tiles.read(24))
            require((int(r['index']),int(r['source']),int(r['key']))==(i,START+i,int(i%30==0)),'index')
            require([n,t,first,key,read,written]==[int(r[k]) for k in ('tile_bytes','core_cycles','first_byte','key','ref_read','ref_written')],'trace mismatch')
            require((read,written)==(0 if key else LAST,LAST),'wrong store traffic')
            require(sha256(refs.read(LAST)).hexdigest()==r['last_sha256'],'ref checksum')
            obu=packet(tiles.read(n),W,H,160,key)
            require(len(obu)==int(r['bytes']) and packets.read(len(obu))==obu,'OBU mismatch')
            sizes.append(len(obu))
            require(r['window_bytes']==('' if i<29 else str(sum(sizes[-30:]))),'window')
        require(not any(f.read(1) for f in (tiles,refs,packets)),'trailing data')
    require(sum(sizes)==stats['output_bytes'] and math.isclose(sum(sizes)*.24/N,stats['kbps']),'bitrate')
    for metric in FIELDS:
        require(math.isclose(mean(float(r[metric]) for r in rows),stats[metric]),metric)
    return rows

def pool(groups):
    rows=[r for group in groups.values() for r in group]
    windows=[int(r['window_bytes']) for r in rows if r['window_bytes']]
    total=sum(int(r['bytes']) for r in rows)
    return dict(scenes=list(groups),pictures=len(rows),obu_bytes=total,kbps=total*.24/len(rows),
                peak_picture_bytes=max(int(r['bytes']) for r in rows),window_count=len(windows),
                peak_window_bytes=max(windows),over_budget_windows=sum(v>100000 for v in windows),
                verified_bytes_per_decoder=len(rows)*LAST,
                **{m:mean(float(r[m]) for r in rows) for m in FIELDS})

def main():
    shared=check_sources()
    scenes=sorted(p.parent.name for p in RESULTS.glob('*/stats.json'))
    groups={s:check(s) for s in scenes}
    calibration=json.loads((RESULTS/'schedule.json').read_text())
    result=dict(scope='Unpaced J Verilator core at native 960x540 and 30 fps, Q160',
                map_inputs_matched=shared,simulator_sha256=sha(SIM),
                requester_calibration=dict(pictures=len(calibration),
                     identical_obus=sum(c['packet_match'] for c in calibration),
                     identical_last=sum(c['last_match'] for c in calibration)),
                all_scenes=pool(groups))
    if all(s in groups for s in ('01','02','03','04')):
        result['scenes_01_04']=pool({s:groups[s] for s in ('01','02','03','04')})
    output=json.dumps(result,indent=2)+'\n'
    (RESULTS/'receipt.json').write_text(output)
    print(output,end='')

if __name__=='__main__': main()
