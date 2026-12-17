#!/usr/bin/env python3
"""Compare only equal-length, hash-matched, independently scored windows."""
from argparse import ArgumentParser
from math import isclose
from pathlib import Path
from statistics import fmean

from report import (ORDER, chart_page, digest, load, require, rows_for, save_table)


def check(data, folder, key, n, control=None):
    result = load(folder/'results.json')
    capture = load(folder/'capture.json')
    require(result['count']==n and result['scene']==key and result['clock_hz']==187500000,
            f'Wrong timeline in {folder}')
    for codec in ('AV01','AV02'):
        reference = data['rows'][codec][:n]
        rows = capture['rows'][codec]
        stats = result[codec]
        require(stats['model']=='vmaf_v0.6.1' and stats['frames']==n and
                stats['ivf_sha256']==digest(folder/f'{codec}.ivf') and
                sum(r['packet_bytes'] for r in rows)==stats['native_bytes'] and
                len(rows)==len(reference)==n and
                [r['ticks'] for r in rows]==[i*6250000 for i in range(n)] and
                [r['raw_sha256'] for r in rows]==[r['raw_sha256'] for r in reference],
                f'Invalid comparison for {folder} {codec}')
        if control is None:
            require([r['packet_sha256'] for r in rows]==[r['packet_sha256'] for r in reference],
                    f'Baseline packets changed in {folder}')
        else:
            require(stats['visible_sha256']==control[codec]['visible_sha256'] and
                    stats['decoder_sha256']==control[codec]['decoder_sha256'] and
                    stats['vmaf_version']==control[codec]['vmaf_version'],
                    f'Scoring pipeline changed in {folder}')
    return result


def stats(result, name):
    r=dict(scene=result['scene'],frames=result['count'],profile=name)
    for c,t in [('AV01','av1'),('AV02','av2')]:
        d=result[c]
        for field,value in [('mbps',d['mbps_at_30fps']),('vmaf',d['mean_vmaf']),
                            ('min_vmaf',d['min_vmaf']),('above_90',d['frames_above_90']),
                            ('peak_packet_bytes',d['peak_bytes']),('keys',len(d['key_indices']))]:
            r[t+'_'+field]=round(value,6)
    return r


def run(root, out, movie, quality_movie):
    out.mkdir(exist_ok=True,parents=True)
    sweep, comparisons, frames, quality = [], [], [], []
    for k in ORDER:
        baseline=load(root/'benchmark'/k/'capture.json')
        six=check(baseline,root/'probe/fresh'/k,k,6)
        sweep.append(stats(six,'detail'))
        for q in (80,104,128):
            trial=check(baseline,root/'drone6'/f'q{q}'/k,k,6,six)
            require(trial['variant']['av2_key_qindex']==q and not trial['variant'].get('adaptive'),
                    'Unexpected sweep variant')
            sweep.append(stats(trial,f'drone-q{q}'))
        control=check(baseline,root/'control30'/k,k,30)
        frozen=check(baseline,root/'drone30/q128'/k,k,30,control)
        selected=check(baseline,root/'adapt30/q128'/k,k,30,control)
        require(not frozen['variant'].get('adaptive') and selected['variant']['adaptive'] and
                frozen['variant']['av2_key_qindex']==selected['variant']['av2_key_qindex']==128,
                'Wrong quantizer or entropy profile')
        for c in ('AV01','AV02'):
            a,b=frozen[c],selected[c]
            require(a['decoded_visible_sha256']==b['decoded_visible_sha256'] and
                    a['key_indices']==b['key_indices'] and isclose(a['mean_vmaf'],b['mean_vmaf']),
                    f'Entropy change affected {c} reconstruction for {k}')
        comparisons.extend([stats(control,'detail'),stats(frozen,'drone-q128'),
                            stats(selected,'drone-q128-adaptive')])
        other=check(baseline,root/'adapt30/q104'/k,k,30,control)
        require(other['variant']['av2_key_qindex']==104 and other['variant']['adaptive'],
                'Unexpected Q104 configuration')
        comparisons.append(stats(other,'drone-q104-adaptive'))
        _,window=rows_for(root/'adapt30/q128',k,root/'benchmark')[:2]
        frames.extend(window)
        quality.extend(rows_for(root/'adapt30/q104',k,root/'benchmark',104)[1])
    save_table(out/'sweep6.csv',sweep)
    save_table(out/'drone30.csv',comparisons)
    save_table(out/'drone-frames.csv',frames)
    (out/'optimized.html').write_text(chart_page(frames,movie))
    save_table(out/'quality-frames.csv',quality)
    (out/'quality.html').write_text(chart_page(quality,quality_movie,104))
    def get(name):
        return [r for r in comparisons if r['profile']==name]
    def cell(r,tag='av2'):
        return f"{r[tag+'_mbps']:.2f} / {r[tag+'_vmaf']:.2f}"
    def delta(a,b):
        return 100*(b/a-1)
    doc=['# Drone experiment · bitrate and VMAF','',
         'Each cell lists **Mb/s / mean VMAF**. The first 30 frames of each flight window '
         'were decoded and scored as a one-second sequence, with the same starting keyframe '
         'boundary and the same reference pixels for each test. All values come from RTL simulation.',
         '', '| Scene | AV1 detail | AV1 cutoff 96 | AV2 detail | AV2 Q128 frozen | AV2 Q128 adaptive | Δ rate vs AV2 detail | Δ VMAF |',
         '|---|---:|---:|---:|---:|---:|---:|---:|']
    old, fixed, new = get('detail'),get('drone-q128'),get('drone-q128-adaptive')
    for a,f,b in zip(old,fixed,new,strict=True):
        doc.append(f'| {ORDER[a["scene"]]} | {cell(a,"av1")} | {cell(b,"av1")} | {cell(a)} | {cell(f)} | {cell(b)} | '
                   f'{delta(a["av2_mbps"],b["av2_mbps"]):+.1f}% | {b["av2_vmaf"]-a["av2_vmaf"]:+.2f} |')
    def avg(group,k):
        return fmean(r['av2_'+k] for r in group)
    doc+=['', f'Across these equal-duration excerpts, AV2 changed from {avg(old,"mbps"):.2f} to '
          f'{avg(new,"mbps"):.2f} Mb/s ({delta(avg(old,"mbps"),avg(new,"mbps")):+.1f}%) and from '
          f'{avg(old,"vmaf"):.2f} to {avg(new,"vmaf"):.2f} mean VMAF. '
          f'{sum(r["av2_vmaf"]>90 for r in new)} of five scene means exceeded 90. '
          f'{sum(r["av2_above_90"] for r in new)} of 150 individual frames exceeded 90.', '',
          '## What changed', '',
          '- The AV1 test drops keyframe AC coefficients with magnitude below 96 before quantization. '
          'The production inter policy is unchanged.',
          '- AV2 uses Q128 on keys and inter frames. If an anchor needs more than the available 32 KiB of '
          'extra coefficients, the encoder finishes the key at full selected precision and forces another key. '
          'It cannot predict from a partially saved picture.',
          f'- Adaptive entropy coding reduced mean rate by {100*(1-avg(new,"mbps")/avg(fixed,"mbps")):.1f}% '
          'relative to frozen Q128. The decoded image hashes and keyframe schedules matched for all 150 frames.',
          '', '## Choosing the key quantizer', '',
          'The additional Q104 adaptive test changes the key quantizer and retains Q128 inter frames. '
          'All five windows were tested with both settings. Each row lists Mb/s / mean VMAF.', '',
          '| Scene | Q128 adaptive | Q104 adaptive | Q128 keys | Q104 keys |', '|---|---:|---:|---:|---:|']
    for a,b in zip(new,get('drone-q104-adaptive'),strict=True):
        doc.append(f'| {ORDER[a["scene"]]} | {cell(a)} | {cell(b)} | {a["av2_keys"]} | {b["av2_keys"]} |')
    doc+=['', 'An excerpt with 30 keys had no inter frames. Those scenes test spatial coding and the '
          'reference capacity limit. They do not demonstrate efficient motion compensation.']
    q104 = get('drone-q104-adaptive')
    doc+=['', '## Averages over the five one-second excerpts', '',
          '| Configuration | Native Mb/s | Mean VMAF | Scenes above 90 | Frames above 90 | Largest packet in bytes |',
          '|---|---:|---:|---:|---:|---:|']
    for label, group, codec in [('AV1 detail',old,'av1'),('AV1 cutoff 96',new,'av1'),
                                ('AV2 detail',old,'av2'),('AV2 Q128 adaptive',new,'av2'),
                                ('AV2 Q104 adaptive',q104,'av2')]:
        rate=fmean(r[codec+'_mbps'] for r in group)
        score=fmean(r[codec+'_vmaf'] for r in group)
        doc.append(f'| {label} | {rate:.2f} | {score:.2f} | '
                   f'{sum(r[codec+"_vmaf"]>90 for r in group)}/5 | '
                   f'{sum(r[codec+"_above_90"] for r in group)}/150 | '
                   f'{max(r[codec+"_peak_packet_bytes"] for r in group):,} |')
    doc+=['', 'Q128 favors lower rate. Q104 trades more bits for higher quality. '
          'The AV1 cutoff reduced its mean rate slightly and reduced its mean VMAF. '
          'Keep the existing AV1 setting for the reference comparison.', '',
          'These are short in-sample comparisons. The Q128 selection used the first six frames of '
          'the same windows. No rate matching or generalization to other flights is implied. '
          'Inspect the key counts, single-picture peaks, minimum scores and individual traces before using a preset.',
          '', '[30-frame comparisons](drone30.csv) · [Q128 traces](drone-frames.csv) · [Q104 traces](quality-frames.csv) · '
          '[Six-frame search](sweep6.csv) · [Capacity experiment](spill.csv) · '
          '[Full 120-frame detail baselines](RESULTS.md) · [Reproduce](README.md)', '']
    (out/'DRONE.md').write_text('\n'.join(doc))
    print('DRONE_PASS',len(frames),'pairs, checked identical Q128 reconstructions')


if __name__=='__main__':
    p=ArgumentParser(description=__doc__)
    p.add_argument('root',type=Path)
    p.add_argument('out',type=Path)
    p.add_argument('--movie',type=Path)
    p.add_argument('--quality-movie',type=Path)
    a=p.parse_args()
    run(a.root,a.out,a.movie,a.quality_movie)
