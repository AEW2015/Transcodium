#!/usr/bin/env python3
"""Check actual routed SU45P implementation and optionally compare a paired stage."""
from pathlib import Path
import argparse
import json
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from budget import digest, parse_hierarchy, route_stats

DEVICE = 'xcsu45p-sbvd529-2-i'
CAPACITY = dict(lut=24000, ff=48000, bram36=72, dsp=96, uram=0)


def matching_encoder(stage, paired):
    shared = [f'camera/rtl/{f}' for f in (
        'imx477_video.v', 'rgb_yuyv.sv', 'imx477_compact_demosaic.sv', 'imx477_av1_source.sv')]
    shared += [f'rtl/{f.name}' for f in sorted((stage/'rtl').glob('*.sv'))]
    if {f.name for f in (stage/'rtl').glob('*.sv')} != {f.name for f in (paired/'rtl').glob('*.sv')}:
        raise ValueError('Different encoder file lists')
    for name in shared:
        if digest(stage/name) != digest(paired/name):
            raise ValueError(f'Encoder or camera source differs in {name}')
    return {name: digest(stage/name) for name in shared}


def check(stage):
    top, state, rows = parse_hierarchy(stage/'hierarchy.rpt', device=DEVICE)
    if top != 'su45_camera_top' or state not in ('Routed', 'Physopt postRoute'):
        raise ValueError(f'Unexpected implementation {top} {state}')
    for suffix in ('/camera/video/receiver', '/camera/ingress', '/encoder/anchor/cache',
                   '/encoder/strips', '/encoder/worker', '/encoder/syntax'):
        if not any(k.endswith(suffix) and v['lut'] for k,v in rows.items()):
            raise ValueError(f'Missing {suffix}')
    if any(re.search('lpddr|hyperram|pcie|/pair$', k, re.I) for k in rows):
        raise ValueError('Unexpected paired or external memory IP')
    used = rows[top]
    margin = {k:v-used[k] for k,v in CAPACITY.items()}
    if min(margin.values()) < 0:
        raise ValueError(f'Exceeded physical capacity {margin}')
    route = route_stats(stage)
    if not route['passed']:
        raise ValueError(route)
    for name in ('bus_skew', 'outputs_min', 'outputs_max'):
        report = (stage/f'{name}.rpt').read_text()
        if 'VIOLATED' in report or 'Slack (MET)' not in report:
            raise ValueError(f'Review {name} timing')
    modules = {k:v for k,v in rows.items() if k.endswith(('/camera','/ingress','/encoder',
               '/strips','/anchor/cache','/video/receiver','/syntax','/worker'))}
    hashes = {name:digest(stage/name) for name in ('source.sha256','su45_camera.pdi',
              'su45_camera.ltx','hierarchy.rpt','timing.rpt','route_status.rpt')}
    return dict(device=DEVICE, top=top, state=state, route=route, used=used, capacity=CAPACITY,
                percent={k:round(100*used[k]/v,2) for k,v in CAPACITY.items() if v},
                margin=margin, modules=modules, sha256=hashes)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('stage', type=Path)
    p.add_argument('--paired', type=Path, help='Check the SCU200 measurement build against this stage')
    args = p.parse_args()
    if args.paired:
        shared = matching_encoder(args.stage, args.paired)
        print(f'Identical encoder and camera sources in {len(shared)} files')
        (args.stage/'shared.json').write_text(json.dumps(shared,indent=2)+'\n')
    result = check(args.stage)
    (args.stage/'resources.json').write_text(json.dumps(result,indent=2)+'\n')
    print(result['device'], result['route'], result['used'], result['percent'])
