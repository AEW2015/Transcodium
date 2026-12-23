"""Compare the on-chip prototype to the experiment's archived B reference runs."""
from pathlib import Path
import csv,struct,sys,json,hashlib,subprocess,statistics
from concurrent.futures import ThreadPoolExecutor
here=Path(__file__).resolve().parent
root=here.parent
sys.path.insert(0,str(root/'B'))
from encode import packet
exe=here/'build/core/obj_dir/Vonchip_top'
sha=lambda b:hashlib.sha256(b).hexdigest()
def run(job):
    scene,height,frames=job
    width={360:640,480:854}[height]
    profile=f'{height}p30'
    source=root/'work'/f'{scene}-{profile}-{frames}.i420'
    cohort='extended' if frames==90 else 'sim'
    ref=root/'evidence'/cohort/('B-'+profile)/scene
    meta=json.loads((ref/'encode.json').read_text())
    assert sha(source.read_bytes())==meta['native_sha256']
    dest=here/'build/core'/f'{scene}-{profile}-{frames}.tiles'
    subprocess.run([exe,source,str(width),str(height),'30','160','30',dest],check=True)
    stream=bytearray()
    cycles=[]; reads=0; writes=0
    with dest.open('rb') as f:
        for n in range(frames):
            size,t,first,key,r,w=struct.unpack('<6I',f.read(24))
            assert key==(n%30==0)
            tile=f.read(size)
            assert size==len(tile)
            stream+=packet(tile,width,height,160,key)
            cycles.append(t)
            reads+=r
            writes+=w
        assert not f.read()
    rows=list(csv.DictReader((ref/'stream.csv').open()))
    rec=dict(scene=scene,height=height,pictures=frames,first_input=meta['start'],source_sha256=meta['native_sha256'],
             same_packets=stream==(ref/'stream.obu').read_bytes(),same_cycles=cycles==[int(x['cycles']) for x in rows],
             same_trace_and_tiles=dest.read_bytes()==(ref/'stream.tiles').read_bytes(),obu_sha256=sha(stream),obu_bytes=len(stream),
             total_cycles=sum(cycles),reads_128b=reads//16,writes_128b=writes//16,simulation_sha256=sha(exe.read_bytes()))
    print(scene,height,frames,rec['same_packets'],rec['same_cycles'],rec['same_trace_and_tiles'],flush=True)
    return rec
if __name__=='__main__':
    scenes=[f'{j:02}' for j in range(1,17)]+['cam']
    jobs=[(i,h,30) for i in scenes for h in (480,360)]+[('01',480,90)]
    with ThreadPoolExecutor(5) as pool:
        rows=list(pool.map(run,jobs))
    with (here/'results/parity.csv').open('w') as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
    print('totals',sum(r['pictures'] for r in rows),sum(r['reads_128b'] for r in rows),sum(r['writes_128b'] for r in rows))
    assert all(r['same_packets'] and r['same_cycles'] and r['same_trace_and_tiles'] for r in rows)
