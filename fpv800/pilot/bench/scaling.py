#!/usr/bin/env python3
"""Build pilot/results/scaling.html with standard Python and local CSV tables only.

Run after pilot/paper/scaling/model.py. No video, JS packages, browser API
or network resources are required to build the standalone companion.
"""
import csv
from hashlib import sha256
import json
import math
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODEL = HERE.parent/'paper'/'scaling'
TARGET = HERE.parent/'results'/'scaling.html'
SIZES = [(640,360),(854,480),(960,540),(1280,720),(1920,1080)]
ANCHOR = 854*480

def read(path, expected):
    contents = path.read_bytes()
    assert sha256(contents).hexdigest()==expected, path
    return list(csv.DictReader(contents.decode('utf-8').splitlines()))

def check(got, expected):
    assert math.isclose(got, float(expected), rel_tol=1e-10, abs_tol=1e-6), (got,expected)

def verify_lengths(clips, pixels, q):
    """Independent workload recurrence in units of 1/294 ms at 98 B/ms."""
    # Three units per byte, 9800 per nominal 30 Hz period. Integer arithmetic
    # avoids recurrent rounding. Percentiles use the same linear convention.
    durations = []
    total = 0
    for clip in clips:
        debt = 0
        for n in clip['sizes']:
            size = (pixels*n+ANCHOR-1)//ANCHOR
            total += size
            debt = max(0,debt-9800)+3*size
            durations.append(debt)
    durations.sort()
    assert len(durations)==int(q['frames'])==14850
    assert sum(x>50*294 for x in durations)==int(q['later_than_50ms'])
    j,remainder=divmod((len(durations)-1)*95,100)
    check((durations[j]*(100-remainder)+durations[j+1]*remainder)/29400,q['service_plus_wait_p95_ms'])
    check(8*total/495000,q['mean_payload_kbps'])

def dataset():
    hashes={f:h for h,f in (s.split() for s in (MODEL/'SHA256SUMS').read_text().splitlines())}
    def rows(filename):
        return read(MODEL/filename,hashes[filename])
    proof,=[r for r in rows('inputs.csv') if r['path']=='reports/manifest.csv']
    manifest=read(HERE.parents[1]/proof['path'],proof['sha256'])
    packets=rows('packet-lengths.csv')
    assert len(manifest)==len(packets)==16
    clips=[]
    for j,(m,p) in enumerate(zip(manifest,packets,strict=True),1):
        assert m['id']==p['scene']==f'{j:02}'
        sizes=[int(n) for n in p['bytes_per_packet'].split()]
        assert min(sizes)>0 and len(sizes)==int(m['frames'])==int(p['frames'])
        clips.append(dict(name=m['id']+'  ·  '+m['video'],sizes=sizes))
    results=[]
    k=[q for q in rows('measured-k.csv') if q['cohort']=='boardK']
    wire=[q for q in rows('wire-replay.csv') if q['link_scenario']=='fixed']
    for geometry,d,m,q,old in zip(SIZES,rows('density.csv'),rows('memory.csv'),wire,k,strict=True):
        w,h=geometry
        assert int(d['width'])==w and all(int(row['height'])==h for row in (d,m,q,old))
        assert q['link_kbps'] in ('784','784.0') and int(old['frames'])==480
        blocks=16*math.ceil(w/64)*math.ceil(h/64)
        px=w*h
        check(784*px/ANCHOR,d['net_equal_visible_kbps'])
        check(px*1000/(ANCHOR*30),d['wire_equal_visible_ms_at_784'])
        assert 272*blocks==int(m['LAST_B']) and 544*blocks==int(m['two_active_regions_B'])
        check(2*272*blocks*30/1e6,m['logical_inter_MBps'])
        check(3*272*blocks*30/1e6,m['axi_inter_MBps'])
        assert 272*6*4*math.ceil(w/64)==int(m['stripe_cache_valid_B'])
        verify_lengths(clips,px,q)
        results.append(dict(w=w,h=h,check=[
            float(d['net_equal_visible_kbps']),float(d['wire_equal_visible_ms_at_784']),
            int(m['LAST_B']),float(m['logical_inter_MBps']),float(m['axi_inter_MBps']),
            float(q['mean_payload_kbps']),float(q['service_plus_wait_p95_ms']),int(q['later_than_50ms'])],
            k=[float(old['mean_scene_kbps']),float(old['d50_vmaf']),float(old['d50_ssim']),int(old['d50_late'])]))
    matched=[]
    for r in sorted(rows('matched-480.csv'),key=lambda q:(q['arch'],q['image']!='stretch')):
        assert int(r['pictures'])==540 and int(r['net_kbps'])==784 and r['entry']=='g001c5q15k45j'
        matched.append([r['arch'],r['image'],float(r['actual_kbps']),float(r['held_vmaf']),
                        float(r['d50_vmaf']),float(r['d50_ssim']),int(r['late_50'])])
    assert [r[:2] for r in matched]==[[a,b] for a in 'FH' for b in ('stretch','radio')]
    return dict(sizes=results,clips=clips,matched=matched)

def main():
    assert __debug__
    source=(HERE/'scaling.template.html').read_text()
    assert source.count('@@DATA@@')==1
    js=json.dumps(dataset(),separators=(',',':'),allow_nan=False).replace('<',r'\u003c')
    page=source.replace('@@DATA@@',js)
    assert not any(v in page for v in ('http://','https://','@import ','fetch(','<script src=','<link '))
    TARGET.write_text(page)
    print('PASS 5 sizes, 14,850 packet lengths, 784 kb/s service, p95 and misses')
    print(TARGET, TARGET.stat().st_size, 'bytes')

if __name__=='__main__':
    main()
