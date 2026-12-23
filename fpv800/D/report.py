#!/usr/bin/env python3
"""Regenerate the implementation summary directly from local Radiant outputs."""
from pathlib import Path
import argparse
from collections import Counter
import csv
import hashlib
import json
import re
import subprocess
import sys


HERE = Path(__file__).resolve().parent
REVIEW = HERE.parent / 'review'
BUILD = HERE / 'build'


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def review(script, *args, allow_timing_errors=False):
    proc = subprocess.run([sys.executable, '-B', REVIEW / script, *args],
                          stdout=subprocess.PIPE, check=False)
    data = json.loads(proc.stdout)
    if proc.returncode:
        errors = data.get('issues', [])
        if not (allow_timing_errors and errors and
                all(error.startswith('Timing failed for ') for error in errors)):
            raise ValueError(errors)
    return data


def same_core(mapping, old):
    old_files = {p.name:digest(p) for p in (old/'inputs').iterdir()}
    new_files = {p.name:digest(p) for p in (mapping/'inputs').iterdir()}
    changes = sorted(k for k in new_files.keys() | old_files.keys()
                     if new_files.get(k) != old_files.get(k))
    if changes != ['ingress_pair.sv']:
        raise ValueError(f'Unexpected input change set {changes}')
    if digest(mapping/'map.tcl') != digest(old/'map.tcl'):
        raise ValueError('map.tcl differs from C')
    for name in ['last_ram.sv','ingress_pair.sv']:
        if new_files[name] != digest(BUILD/'staged/rtl'/name):
            raise ValueError(f'Stale staging of {name}')
    if new_files['last_ram.sv'] != digest(HERE.parent/'C/last_ram.sv'):
        raise ValueError('RAM differs from mapped copy')
    if new_files['ingress_pair.sv'] != 'b2cf2e518c95217b1b4c4a9202c660259c72a87f183812243b08a4cce303dafa':
        raise ValueError('Unexpected D ingress variant')
    if digest(old/'inputs.sha256') != 'e61df502904a33dd87fd1c0777494041bbaa9b42401aa0e4c51499886704e879':
        raise ValueError('Unexpected original C source manifest')
    return {'C_manifest':digest(old/'inputs.sha256'), 'input_changes':changes,
            'D_changed_hashes':{k:new_files[k] for k in changes},
            'unchanged_inputs':len(new_files)-len(changes)}


def requester(mapping):
    validation = HERE/'verify/results.json'
    if not validation.exists():
        return None
    evidence = json.loads(validation.read_text())
    if evidence.get('status') != 'PASS':
        raise ValueError('Requester validation did not pass')
    sources = ['dma_bench_wide.sv','dma_bench.sv',*(BUILD/'staged/rtl/rtl.f').read_text().splitlines()]
    expected = {name:digest(mapping/'inputs'/name) for name in sources}
    if evidence['elaborated_map_sha256'] != expected:
        raise ValueError('Requester model and implementation differ')
    frames = validation.with_name('frames.csv')
    if digest(frames) != evidence['artifact_sha256']['frames.csv']:
        raise ValueError('Requester frame trace changed after validation')
    result = dict(receipt_sha256=digest(validation),frames_sha256=digest(frames),
                  matched_sources=len(expected),totals=evidence['totals'],
                  rejected_requests=len(evidence['rejected']))
    camera = validation.with_name('camera-results.json')
    if camera.is_file():
        receipt = json.loads(camera.read_text())
        if receipt['status'] != 'PASS' or receipt['decoders'] != evidence['decoders']:
            raise ValueError('Camera requester validation did not pass')
        result['camera_replay'] = {
            key: sum(row[key] for row in receipt['reports'].values())
            for key in ('pictures','last_bytes','reads','writes')}
        result['camera_replay']['receipt_sha256'] = digest(camera)
    return result


def settings(mapping):
    text = (mapping/'inputs/ingress_pair.sv').read_text()
    if "pad_words = 8'd64;" not in text or "prefix_words = 16'd61440;" not in text:
        raise ValueError('Wrong D transport settings')
    assignments = re.findall(r"5'd(\d+): begin sb_x_last<=5'd(\d+); sb_y_last<=5'd(\d+); "
                             r"blocks<=13'd(\d+); budget<=16'd(\d+); step_q12<=16'd(\d+); end", text)
    expected = []
    configs = []
    for j, fps in enumerate((30,24,20,15)):
        for i, (w,h) in enumerate(((640,360),(854,480))):
            x,y = (w-1)//64, (h-1)//64
            n = 16*(x+1)*(y+1)
            budget = 100000//fps-64
            step = ((budget-135)*4096+n//2)//n
            expected.append((8*j+i,x,y,n,budget,step))
            configs.append(dict(width=w,height=h,fps=fps,profile=8*j+i,blocks=n,
                                bytes_each_direction=n*272,inter_MBps=2*n*272*fps/1e6,
                                tile_budget=budget,step_q12=step,
                                pad_words_per_block=64,output_zero_prefix_bytes=491520,
                                input_relocated_bytes=n*256,input_tail_bytes=3133440-n*640))
    if [tuple(map(int,record)) for record in assignments] != expected:
        raise ValueError('Rate or shape table differs from C')
    return configs


def ram(mapping):
    path = mapping/'certuspro-nx/impl/dual_impl_map.hrr'
    text = path.read_text()
    area = text.split('Report for cell last_ram\n')[1].split('SUB MODULES')[0].split('---')[0]
    counts = {name:json.loads(n) for name,n in re.findall(r'^\s+(\w+)\s+([\d.]+)\s+[\d.]+$',area,re.M)}
    if counts['LRAM'] != 4 or counts['EBR'] != 120:
        raise ValueError(f'Unexpected LAST memory implementation {counts}')
    netlist = path.with_name('dual_impl.vm')
    core = netlist.read_text().split('module last_ram (',1)[1].split('endmodule',1)[0]
    macros = Counter(re.findall(r'^ +(\w+(?:512K|16K)) ',core,re.M))
    settings = Counter(re.findall(r'^\s*defparam .*?\.([A-Z_]+)="(\w+)";',core,re.M))
    if macros != {'PDPSC16K':120, 'SP512K':4}:
        raise ValueError(macros)
    for prop, value, count in (
            ('DATA_WIDTH_W','X36',120), ('DATA_WIDTH_R','X36',120),
            ('OUTREG','BYPASSED',120), ('OUTREG','NO_REG',4), ('ECC_BYTE_SEL','BYTE_EN',4)):
        if settings[prop,value] != count:
            raise ValueError(f'Memory mode mismatch {prop} {value}')
    widths = Counter(re.findall(r'BLOCK_SIZE="\[(\d+),512\]"',core))
    if widths != {'36':60, '28':60}:
        raise ValueError(f'Unexpected EBR packing {widths}')
    blocks = re.findall(r'^ +(?:PDPSC16K|SP512K) .*?\(\n(.*?)\n\)',core,re.M|re.S)
    if len(blocks) != 124:
        raise ValueError('Incomplete RAM clock inspection')
    for block in blocks:
        if '.CLK(codec_clk)' not in block:
            raise ValueError('Memory has unexpected clock')
    return dict(hrr_sha256=digest(path), last_ram_cells=counts,
                netlist_sha256=digest(netlist), last_ram_primitives=macros,
                EBR_payload_widths=widths)


def route(mapping, directory):
    seed = int((directory/'seed').read_text())
    if int((directory/'route.status').read_text()) != 0:
        raise ValueError(f'PAR or STA failed to finish on seed {seed}')
    par = (directory/'par.log').read_text()
    if f'par -w -t {seed} -hos -cores 2 -hsp m' not in par:
        raise ValueError('Seed or hold parameters changed')
    has_bit = (directory/'routed.bit').is_file()
    options = [] if has_bit else ['--before-drc']
    result = review('audit.py',directory,'--map',mapping,*options,allow_timing_errors=not has_bit)
    section = result['route']
    ep = review('endpoints.py',directory/'routed.twr')
    if ep['sha256'] != section['hashes']['routed.twr']:
        raise ValueError('Endpoint review refers to a different timing database')
    endpoint_min = {}
    for corner,entry in ep['corners'].items():
        if any(entry[k] for k in ('unlisted_control_pins','unlisted_reset_pins','payload_counts_differing_from_r16z_s5')):
            raise ValueError(f'Endpoint discrepancy on {seed} {corner}')
        endpoint_min[corner] = min(v['min_ns'] for v in entry['groups'].values())
    (directory/'endpoints.json').write_text(json.dumps(ep,indent=2)+'\n')
    slices = int(re.findall(r'^ +SLICE +(\d+)/39936',par,re.M)[-1])
    return dict(seed=seed,scope=result['scope'], status=result['status'], issues=result['issues'],
                slices=slices, coverage_percent=section['constraint_coverage_pct'],
                uncovered_pins=section['connections']['uncovered_physical_terminals'],
                corners=section['corners'], endpoint_min_slack_ns=endpoint_min, hashes=section['hashes'])


def release_table(artifact, target, seed):
    candidates = [x for x in artifact['routes'] if x['seed'] == seed]
    if len(candidates) != 1 or candidates[0]['status'] != 'PASS_IN_SCOPE' or 'routed.bit' not in candidates[0]['hashes']:
        raise ValueError('Release requires one matching signed-off seed')
    selected = candidates[0]
    slack = {k+'_ns':v['worst']['slack_ns'] for k,v in selected['corners'].items()}
    res = {k:v['used'] for k,v in artifact['map']['resources'].items()}
    row = dict(design='D', stage=f'seed {seed}', LUT4=res['LUT4s'], FF=res['SLICE registers'],
               slices=selected['slices'], EBR=res['Block RAMs'], LRAM=res['Large RAMs'],
               MULT9=int(2*res['Multipliers (18x18)']), ACC54=res['ACC54'],
               **slack, cover_pct=selected['coverage_percent'])
    artifact['release'] = dict(seed=seed, image_sha256=selected['hashes']['routed.bit'])
    with target.open('w',newline='') as f:
        writer = csv.DictWriter(f,fieldnames=list(row))
        writer.writeheader()
        writer.writerow(row)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--map',default='map')
    cli.add_argument('--output',type=Path,default=HERE/'implementation.json')
    cli.add_argument('--release',type=int)
    cli.add_argument('routes',nargs='*')
    args = cli.parse_args()
    mapping = BUILD / args.map
    check = review('audit.py','--map',mapping)
    artifact = dict(map=check['map'],audit_sha256=check['check_sha256'],
                    comparison=same_core(mapping,HERE.parent/'C/build/map'),
                    hierarchy=ram(mapping),profiles=settings(mapping),requester=requester(mapping),
                    routes=[route(mapping,BUILD / name) for name in args.routes])
    if args.release is not None:
        release_table(artifact,args.output.with_suffix('.csv'),args.release)
    args.output.write_text(json.dumps(artifact,indent=2)+'\n')
    print(args.output)
