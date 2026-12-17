#!/usr/bin/env python3
"""Check paired six-picture reruns at two AV2 spill capacities."""
from argparse import ArgumentParser
from report import ORDER, MANIFEST, load, require, digest, save_table
from pathlib import Path


def compare(base, folder, key):
    reference = load(base/key/'capture.json')
    av1 = None
    baseline_sim = None
    for build, size in [('fresh',32),('spill256',256)]:
        d = folder/build/key
        r = load(d/'results.json')
        c = load(d/'capture.json')
        require(r['count']==6 and r['scene']==key and r['AV02']['model']=='vmaf_v0.6.1'
                and reference['count']==MANIFEST['tests'][key]['frames']
                and r['simulator_sha256'] != baseline_sim,
                f'Wrong build or scene for {key}')
        for codec in ('AV01','AV02'):
            require(digest(d/f'{codec}.ivf')==r[codec]['ivf_sha256'],f'Bad {key} stream')
            for a,b in zip(reference['rows'][codec][:6],c['rows'][codec],strict=True):
                require(a['raw_sha256']==b['raw_sha256'], 'Different source pictures')
                if codec=='AV01' or size==32:
                    require(a['packet_sha256']==b['packet_sha256'], 'Control packet changed')
        if size==32:
            baseline_sim = r['simulator_sha256']
            av1 = r['AV01']['decoded_visible_sha256']
        require(av1==r['AV01']['decoded_visible_sha256'], 'Different AV1 reconstruction')
        info=r['AV02']
        yield dict(scene=key,frames=6,spill_kib=size,keys=len(info['key_indices']),
                   mean_mbps=round(info['mbps_at_30fps'],6),peak_packet_bytes=info['peak_bytes'],
                   mean_vmaf=round(info['mean_vmaf'],6),min_vmaf=info['min_vmaf'],
                   last_max_ms=round(info['simulated_issue_to_entropy_ms']['last_byte']['peak'],6))


if __name__=='__main__':
    p=ArgumentParser(description=__doc__)
    p.add_argument('all_frames',type=Path)
    p.add_argument('short_runs',type=Path)
    p.add_argument('csv',type=Path)
    args=p.parse_args()
    rows=[row for k in ORDER for row in compare(args.all_frames,args.short_runs,k)]
    save_table(args.csv,rows)
    print('PROBE_PASS',len(rows),'six-frame replays')
