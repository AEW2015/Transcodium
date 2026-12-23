#!/usr/bin/env python3
"""Generate white-paper evidence tables using the archived reports, no video or CAD tools.

Run with system python3. The working tree and original suite receipts are read-only.
Measured results and arithmetic projections are emitted in separate files.
"""
from pathlib import Path
import argparse
from statistics import mean
import csv
import hashlib
import json
import math
import re

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent.parent  # fpv800
SUITE = Path.home()/'Videos/certuspro-suite/unique'
SIZES = [(640,360),(854,480),(960,540),(1280,720),(1920,1080)]
FPS, GROSS, NET = 30, 800, 784  # frames per second, decimal kb/s
FPS_MS = 1000/FPS
BASE_PX, BASE_BLOCKS = 854*480, 56*32
RECORD = 272
FREQ_HZ = 250e6/3
HOST = 'g001c5q15k45j'
IDS = [f'{i:02}' for i in range(1,17)]
SOURCES = {}

def source(path, sha=None):
    p = ROOT/path
    key = str(p.relative_to(ROOT)) if p.is_relative_to(ROOT) else '~/Videos/certuspro-suite/unique/'+str(p.relative_to(SUITE))
    content = p.read_bytes()
    digest = hashlib.sha256(content).hexdigest()
    assert SOURCES.setdefault(key,digest)==digest
    if sha is not None:
        assert digest==sha, key
    return content.decode('utf-8')

def load(path, sha=None):
    return list(csv.DictReader(source(path,sha).splitlines()))

def write(name, rows):
    assert rows and all(r.keys()==rows[0].keys() for r in rows)
    with (HERE/name).open('w', newline='') as f:
        writer = csv.DictWriter(f,rows[0],lineterminator='\n')
        writer.writeheader()
        for row in rows:
            writer.writerow({k:round(v,9) if isinstance(v,float) else v for k,v in row.items()})

def ceildiv(n,d):
    return (n+d-1)//d

def percentile(data, fraction=.95):
    v = sorted(data)
    i = (len(v)-1)*fraction
    j = int(i)
    return v[j]+(i-j)*(v[math.ceil(i)]-v[j])

def close(actual,expected):
    assert math.isclose(actual,float(expected),abs_tol=1e-6,rel_tol=1e-10), (actual,expected)

def measured_banks():
    """Map reports give totals. Synplify's area hierarchy includes the SAD child."""
    out=[]
    for r in load('pilot/results/tune_hardware.csv'):
        a=r['arch']
        d=ROOT/a/'build/map_radio'
        impl=d/'certuspro-nx/impl'
        mapping=source(impl/'dual_impl.mrp')
        hierarchy=source(impl/'rpt_bridge_top_x4_areasrr.htm')
        def banks(cell, primitive):
            sections=re.split(r'#+\s+Utilization report for\s+cell:\s+(\S+)\s+#+',hierarchy)
            area=dict(zip(sections[1::2],sections[2::2]))[cell]
            return int(re.search(r'^'+primitive+r'\s+(\d+)',area,re.M)[1])
        for tag, resource, capacity in [('EBR','Block RAMs',208),('LRAM','Large RAMs',7)]:
            assert re.search(r'Number of '+resource+r':\s+'+r[tag]+r' out of '+str(capacity),mapping)
        cache=banks('motion_cache','PDPSC16K')
        spatial=banks('aligned_sad','PDPSC16K')
        assert (cache,spatial)==(49,1)
        last_ebr=last_lram=0
        if a=='F':
            last_ebr=banks('last_pairs','PDPSC16K')
            last_lram=banks('last_pairs','SP512K')
            assert (last_ebr,last_lram)==(120,4)
            ram=source(d/'inputs/last_ram.sv')
            assert "15'd30464" in ram and 'SP512K' in ram
        else:
            assert a=='H'
            axi=source(d/'inputs/motion_axi.sv')
            assert "STRIDE=30'h00400000" in axi and "BASE = 30'h01000000" in axi
            assert [int(v) for v in re.findall(r"beats=17'd(\d+);",axi)]==[8160,15232,18360,32640,69360]
        ingress=source(d/'inputs/ingress_pair.sv')
        assert "budget<=16'd3186; step_q12<=16'd7163" in ingress
        assert "budget<=16'd3269; step_q12<=16'd7163" in source(ROOT/a/'build/map_stretch/inputs/ingress_pair.sv')
        c=source(d/'inputs/motion_cache.sv')
        assert 'candidate < 11' in c and 'beat == 15' in c and 'beat < 17' in c
        assert 'k<12' in c and 'lane<4' in c and 'ram [0:511]' in c
        out.append(dict(arch=a,image=r['bitstream'],total_ebr=int(r['EBR']),total_lram=int(r['LRAM']),
                        last_ebr=last_ebr,last_lram=last_lram,cache_data_ebr=cache-spatial,
                        spatial_ebr=spatial,other_ebr=int(r['EBR'])-cache-last_ebr,
                        other_lram=int(r['LRAM'])-last_lram))
    assert {r['arch'] for r in out}=={'F','H'}
    j,=[r for r in load('E/results/implementation.csv') if r['arch']=='J' and r['stage']=='SRAM tested']
    assert (j['EBR'],j['LRAM'])==('189','5')
    assert '36719' in source('J/last_ram.sv')
    assert '(self.n,272)' in source('review/last.py')
    return out

def geometry(w,h):
    cols=4*ceildiv(w,64)
    rows=4*ceildiv(h,64)
    b=cols*rows
    px=w*h
    return dict(width=w,height=h,fps=FPS,coded_width=cols*16,coded_height=rows*16,
                visible_pixels=px,blocks=b,raw_i420_B=px*3//2)

def scenario(g):
    px=g['visible_pixels']
    b=g['blocks']
    f=px/BASE_PX
    # Equal net AV1 bits per input pixel, or equal bits per coded 16x16 record.
    return dict(**g,area_ratio=f,net_bpp_at_784=NET*1000/(px*FPS),net_bits_per_block_at_784=NET*1000/(FPS*b),
                gross_equal_visible_kbps=GROSS*f,net_equal_visible_kbps=NET*f,
                net_equal_block_kbps=NET*b/BASE_BLOCKS,net_equal_visible_B_per_frame=NET*1000*f/(FPS*8),
                wire_equal_visible_ms_at_784=FPS_MS*f,
                wire_equal_visible_ms_at_scaled_link=FPS_MS,constant_load_backlog_ms_per_s=max(0,f-1)*1000,
                max_fps_equal_visible_at_784=FPS/f,wire_3250B_ms_at_784=3250*8/NET,
                wire_3250B_ms_at_800=3250*8/GROSS)

def memory(g):
    b=g['blocks']
    m=b*RECORD
    cols=g['coded_width']//16
    # A stripe cache uses six rows and two parities per row. Each 128-bit bank
    # comprises four 512x32 EBRs. LAST uses 4x16Kx32 LRAM on its even side.
    pair_depth=17*cols//2
    cache_ebr=12*4*ceildiv(pair_depth,512)
    side_words=17*b//2
    odd=4*ceildiv(side_words,512)
    spill=4*ceildiv(max(0,side_words-16384),512)
    return dict(height=g['height'],records=b,LAST_B=m,LAST_KiB=m/1024,
                two_active_regions_B=2*m,axi_beats_per_picture=m//32,
                stripe_cache_valid_B=6*cols*RECORD,cache_words_per_bank=pair_depth,
                same_layout_cache_ebr=cache_ebr,same_layout_odd_ebr=odd,same_layout_even_spill_ebr=spill,
                estimated_F_ebr_5lram=31+odd+spill+cache_ebr,
                original_parity_depths_fit=(side_words<=30*512 and side_words<=16384 and pair_depth<=512),
                logical_inter_MBps=2*m*FPS/1e6,axi_inter_MBps=3*m*FPS/1e6,
                axi_one_key_per_30_MBps=m*(3*FPS-1)/1e6,
                H11_min_search_ms=176*b*1000/FREQ_HZ,
                H11_min_scan_replay_ms=193*b*1000/FREQ_HZ,
                axi_single_direction_model_peak_fraction=2*m*FPS/(32*FREQ_HZ))

def grid(g):
    """Sensitivity at fixed output cadence. Target means are ideal steady loads."""
    mem=memory(g)
    rho=NET*1000/(FPS*BASE_PX)
    for net in (400,784,800,1000,1500,2000,4000):
        bits=net*1000/FPS
        yield dict(height=g['height'],net_AV1_kbps=net,gross_kbps_if_2pct_reserved=net/.98,
                   bits_per_visible_pixel=bits/g['visible_pixels'],
                   density_relative_to_480p_784=bits/g['visible_pixels']/rho,
                   bits_per_coded_block=bits/g['blocks'],mean_packet_B=bits/8,
                   mean_service_ms_at_fixed_784=bits/NET,
                   min_payload_link_for_30fps_kbps=net,
                   LAST_B=mem['LAST_B'],axi_inter_MBps=mem['axi_inter_MBps'])

def k_measurements(geometries, manifest):
    """Verify all K reference traffic against the counted bytes, excluding live runs."""
    modes={'boardK','boardK-full','boardK-refresh-full'}
    profiles=[r for r in load('E/results/profiles.csv') if r['group'] in modes]
    table=lambda path:{(r['group'],int(r['height']),r['scene']):r for r in load(path)
                       if r['group'] in modes and r['scene'] in IDS}
    clips=table('E/results/scenes.csv')
    counters=table('E/results/memory.csv')
    assert len(clips)==16*9 and clips.keys()==counters.keys() and len(profiles)==9
    sources={}
    result=[]
    for p in profiles:
        group,h=p['group'],int(p['height'])
        g=geometries[h]
        m=g['blocks']*RECORD
        rows=[]
        traffic=keys=total=0
        for i in IDS:
            r=clips[group,h,i]
            c=counters[group,h,i]
            assert r['arch']=='K' and r['evidence']=='FPGA replay' and c['model']=='False'
            n=int(r['frames'])
            k=int(r['keys'])
            assert int(r['width'])==g['width'] and r['fps']=='30' and r['first']=='0'
            assert int(c['frames'])==int(r['coded'])==int(r['decoded'])==n
            assert int(r['reference_pcie_bytes'])==int(r['decoder_drops'])==0
            assert n==(30 if group=='boardK' else int(manifest[i]['frames']))
            if group=='boardK':
                assert k==1
            else:
                assert r['src_sha256']==manifest[i]['sha256']
            assert sources.setdefault((n,i),r['src_sha256'])==r['src_sha256']
            assert int(c['prior_B'])==(n-k)*m and int(c['written_B'])==int(c['verified_B'])==n*m
            traffic+=(3*n-k)*m
            total+=n
            keys+=k
            rows.append(r)
        assert total==int(p['frames']) and sum(int(r['d50_late']) for r in rows)==int(p['d50_late'])
        for field in ['held_vmaf','d50_vmaf','held_ssim','d50_ssim','kbps']:
            close(mean(float(r[field]) for r in rows),p[field])
        # K profile data use equal clip weighting. The ratio from summed counters
        # weights the longer first clip more, reported separately.
        close(mean(float(counters[group,h,i]['axi_MBps']) for i in IDS),p['axi_MBps'])
        result.append(dict(cohort=group,height=h,clips=16,frames=total,keys=keys,
            mean_scene_kbps=float(p['kbps']),held_vmaf=float(p['held_vmaf']),d50_vmaf=float(p['d50_vmaf']),
            held_ssim=float(p['held_ssim']),d50_ssim=float(p['d50_ssim']),
            flight_d50_vmaf=mean(float(r['d50_vmaf']) for r in rows[:2]),
            d50_late=int(p['d50_late']),delay_p95_ms=float(p['delay_p95']),
            axi_payload_B=traffic,axi_MBps_pooled=traffic*FPS/total/1e6,
            axi_MBps_equal_scene=float(p['axi_MBps'])))
    return result

def packet_records(r):
    """Use only small records, with per-session receipt checks."""
    path=ROOT/'pilot'/r['file']
    proofs=json.loads(source(path/'verified.json',r['receipts']))
    rows=load(path/'stream.csv',proofs['stream.csv'])
    sizes=[int(x['bytes']) for x in rows]
    keys=[j for j,x in enumerate(rows) if int(x['key'])]
    assert len(rows)==int(r['frames']) and len(keys)==int(r['keys'])
    assert keys[0]==0 and min(sizes)>0
    return sizes,keys

def matched_training():
    identity={}
    records=[]
    for arm,image in [('sweep','stretch'),('tune','radio')]:
        sessions=load(f'pilot/results/{arm}_sessions.csv')
        profiles=load(f'pilot/results/{arm}_summary.csv')
        for a in 'FH':
            q,=[r for r in profiles if r['arch']==a and r['entry']==HOST and r['scope']=='screen_flight']
            ss=[r for r in sessions if r['arch']==a and r['entry']==HOST]
            assert sorted(r['scene'] for r in ss)==['01','02']
            payload=total=keys=0
            for s in ss:
                sizes,key_indices=packet_records(s)
                assert len(sizes)==270
                fingerprint=(s['source_sha256'],s['input_sha256'],s['filtered_sha256'],tuple(key_indices))
                assert identity.setdefault(s['scene'],fingerprint)==fingerprint
                if a=='H':
                    assert int(s['bytes_written'])==int(s['bytes_readback'])==len(sizes)*487424
                    assert int(s['bytes_prior'])==(len(sizes)-len(key_indices))*487424
                payload+=sum(sizes)
                total+=len(sizes)
                keys+=len(key_indices)
            assert total==int(q['packets']) and keys==int(q['keys']) and int(q['net_kbps'])==NET
            assert q['guarded']=='True' and int(q['peak_payload_second'])<=98000 and q['pace']=='30 Hz'
            close(payload*8*FPS/(1000*total),q['kbps'])
            close(487424*(2*total-keys)*FPS/(total*1e6),q['logical_MBps'])
            close(487424*(3*total-keys)*FPS/(total*1e6) if a=='H' else 0,q['axi_MBps'])
            records.append(dict(arch=a,image=image,entry=HOST,pictures=total,keys=keys,
                tile_threshold_B=3269 if image=='stretch' else 3186,net_kbps=NET,
                actual_kbps=float(q['kbps']),peak_packet_B=int(q['peak_bytes']),
                peak_30_B=int(q['max_rolling_bytes']),peak_admitted_second_B=int(q['peak_payload_second']),
                held_vmaf=float(q['held_vmaf']),d50_vmaf=float(q['d50_vmaf']),
                held_ssim=float(q['held_ssim']),d50_ssim=float(q['d50_ssim']),
                late_50=int(q['late']),delivery_p95_ms=float(q['delay_p95']),
                logical_MBps=float(q['logical_MBps']),axi_MBps=float(q['axi_MBps'])))
    return records

def measured_lengths(manifest):
    """Extract one small integer series per scene. No image or codec data."""
    entries=load('pilot/results/radioF_sessions.csv')
    assert sorted(r['scene'] for r in entries)==IDS
    output=[]
    for s in sorted(entries,key=lambda r:r["scene"]):
        assert s['arch']=='F' and s['entry']==HOST and s['source_sha256']==manifest[s['scene']]['sha256']
        sizes,_=packet_records(s)
        assert len(sizes)==int(manifest[s['scene']]['frames'])
        output.append(dict(scene=s["scene"],frames=len(sizes),stream_sha256=s["bitstream_sha256"],
                           bytes_per_packet=" ".join(map(str,sizes))))
    profile,=[r for r in load('pilot/results/radioF_summary.csv') if r['scope']=='full_suite']
    close(sum(sum(map(int,s['bytes_per_packet'].split())) for s in output)*8/495000,profile['kbps'])
    return output

def wire_replay(geometries, lengths):
    """Rescale real packet lengths in area proportion. Ideal service only, no encoder.

    Arrivals are exactly periodic. A separate clock starts at zero for each clip.
    """
    assert [q['scene'] for q in lengths]==IDS
    streams=[list(map(int,r['bytes_per_packet'].split())) for r in lengths]
    assert [len(s) for s in streams]==[1350]+[900]*15
    assert min(min(s) for s in streams)>0
    records=[]
    for g in geometries.values():
        px=g['visible_pixels']
        scale=px/BASE_PX
        for mode,link in [('fixed',NET),('area_scaled',NET*scale)]:
            delays=[];waits=[];sizes=[]
            for session in streams:
                end=0.
                for i,b in enumerate(session):
                    z=ceildiv(px*b,BASE_PX)
                    tick=i*FPS_MS
                    waits.append(max(0.,end-tick))
                    end=max(tick,end)+8*z/link
                    delays.append(end-tick)
                    sizes.append(z)
            records.append(dict(height=g['height'],link_scenario=mode,link_kbps=link,
                frames=len(sizes),mean_payload_kbps=sum(sizes)*8/495000,
                max_packet_B=max(sizes),max_wire_service_ms=8*max(sizes)/link,
                wait_p99_ms=percentile(waits,.99),max_wait_ms=max(waits),
                service_plus_wait_p95_ms=percentile(delays),
                later_than_50ms=sum(x>50 for x in delays)))
    return records

def prior_rates(manifest):
    """Prior independent quad design. Its rates and scores never fit the model."""
    rows=load(SUITE/'evidence/r7s8-unique/measurements.csv')
    assert len(rows)==64
    result=[]
    for cap,fps in [(2,5),(5,10),(10,30),(20,30)]:
        batch=[r for r in rows if int(r['cap_Mbps'])==cap]
        assert sorted(r['id'] for r in batch)==IDS
        for r in batch:
            assert manifest[r['id']]['sha256']==r['raw_sha256']
            assert int(r['input_frames'])==int(manifest[r['id']]['frames'])
            assert int(r['coded_frames'])*FPS==int(r['input_frames'])*fps and float(r['fps'])==fps
            assert int(r['over_cap_windows'])==0
        bitstream,={r['bitstream_sha256'] for r in batch}
        total=sum(int(r['input_frames']) for r in batch)
        assert total==14850
        def weighted(field):
            return sum(float(r[field])*int(r['input_frames']) for r in batch)/total
        result.append(dict(cohort='r7s8',height=1080,cap_Mbps=cap,source_fps=FPS,coded_fps=fps,
            source_ticks=total,actual_Mbps=weighted('mean_Mbps'),
            held_vmaf_equal_scene=mean(float(r['held_vmaf']) for r in batch),
            held_vmaf_frame_weighted=weighted('held_vmaf'),image=bitstream))
    return result

def read_local(name):
    with (HERE/name).open() as f:
        return list(csv.DictReader(f))

def main(offline=False):
    assert __debug__
    gs={h:geometry(w,h) for w,h in SIZES}
    measured={}
    if offline:
        # The portable archive holds the measured summaries, not the full logs.
        lengths=read_local('packet-lengths.csv')
        k_data=read_local('measured-k.csv')
        banks=read_local('banks.csv')
    else:
        manifest={r['id']:r for r in load('reports/manifest.csv')}
        assert sorted(manifest)==IDS and source('reports/manifest.csv')==source(SUITE/'manifest.csv')
        lengths=measured_lengths(manifest)
        k_data=k_measurements(gs,manifest)
        banks=measured_banks()
        measured={'banks.csv':banks,'measured-k.csv':k_data,'matched-480.csv':matched_training(),
                  'prior-rate.csv':prior_rates(manifest),'packet-lengths.csv':lengths}
    outputs={'density.csv':[scenario(g) for g in gs.values()],
             'grid.csv':[row for g in gs.values() for row in grid(g)],
             'memory.csv':[memory(g) for g in gs.values()],
             'wire-replay.csv':wire_replay(gs,lengths)}
    f,=[r for r in banks if r['arch']=='F']
    assert outputs['memory.csv'][1]['estimated_F_ebr_5lram']==int(f['total_ebr'])
    short=[r for r in k_data if r['cohort']=='boardK']
    for k,mem in zip(short,outputs['memory.csv'],strict=True):
        assert int(k['height'])==mem['height']
        close(mem['axi_one_key_per_30_MBps'],k['axi_MBps_pooled'])
    for name,rows in {**measured,**outputs}.items():
        write(name,rows)
        print(name,len(rows),'rows')
    if not offline:
        write('inputs.csv',[dict(path=path,sha256=SOURCES[path]) for path in sorted(SOURCES)])
        print('Verified',len(SOURCES),'input files')

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--offline',action='store_true',
                        help='regenerate estimates from local measured tables only')
    main(parser.parse_args().offline)
