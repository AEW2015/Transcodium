#!/usr/bin/env python3
"""Verify the staged AV2 design, actual Vivado route and optional paired source hashes."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from budget import digest, parse_hierarchy, route_stats

PART = {'su45': 'xcsu45p-sbvd529-2-i', 'scu200': 'xcsu200p-sbva1024-2-e'}
TOP = {'su45': 'su45_camera_top', 'scu200': 'xilinx_pcie4_uscale_ep'}
CAPACITY = dict(lut=24000, ff=48000, bram36=72, dsp=96, uram=0)
COMMON = ('/encoder', '/encoder/syntax')


def inputs(stage):
    subprocess.run(['sha256sum', '--quiet', '-c', 'source.sha256'], check=True, cwd=stage)
    target = (stage/'target.txt').read_text().strip()
    if target not in PART:
        raise ValueError(f'Unknown target {target}')
    files = [*sorted((stage/'rtl').glob('*.sv')), *sorted((stage/'camera/rtl').glob('*'))]
    if not {'av2_ac_forward.sv', 'av2_ac_inverse.sv', 'av2_ac_symbols.sv',
            'av2_ac_strips.sv', 'av2_ac_predict.sv', 'av2_ac_tables.sv',
            'av2_stream.sv', 'av2_predict.sv', 'av2_range.sv', 'av2_syntax.sv',
            'av2_means.sv'} <= {p.name for p in files}:
        raise ValueError('Incomplete AV2 sources')
    motion = (stage/'motion.txt').exists()
    if motion and (stage/'motion.txt').read_text().strip() != 'inter_qindex=128':
        raise ValueError('Unexpected motion profile')
    encoder = ("av2_stream #(.AC(1'b1),.MOTION(1'b1)) encoder (" if motion else "av2_stream #(.AC(1'b1)) encoder (")
    profile = "32'h80380450" if motion else "32'h80380350"
    burst = (stage/'burst.txt').exists()
    detail = (stage/'detail.txt').exists()
    adaptive = (stage/'adaptive.txt').exists()
    extras = {'av2_adaptive.sv', 'av2_adaptive_tables.sv'}
    if extras.intersection(p.name for p in files) != (extras if adaptive else set()):
        raise ValueError('Unexpected or missing adaptive AV2 RTL')
    if adaptive and target == 'su45':
        if not detail or (stage/'adaptive.txt').read_text().strip() != 'packet(tile, index, ac=True, motion=True, adaptive=True)':
            raise ValueError('Expected standalone detail and adaptive packet flags')
    cam8_adaptive = adaptive and target == 'scu200'
    if burst or detail or adaptive:
        if not motion or sum((burst, detail, cam8_adaptive)) != 1:
            raise ValueError('Ambiguous AV2 profile')
        if cam8_adaptive:
            marker, tag = 'adaptive.txt', '80380750'
        else:
            marker, tag = ('detail.txt', '80380650') if detail else ('burst.txt', '80380550')
        if (stage/marker).read_text().strip() != f'profile={tag}':
            raise ValueError('Unexpected AV2 profile')
        if not {'av2_budget.sv', 'av2_superblock.sv'} <= {p.name for p in files}:
            raise ValueError('Missing burst RTL')
        if (detail or adaptive) and not (stage/'rtl/av2_luma_step.sv').is_file():
            raise ValueError('Missing detail detector')
        option = ",.DETAIL(1'b1)" if detail or adaptive else ""
        if adaptive:
            option += ",.ADAPTIVE(1'b1)"
        encoder = f"av2_stream #(.AC(1'b1),.MOTION(1'b1),.BURST(1'b1){option}) encoder ("
        profile = f"32'h{tag}"
    if encoder not in (stage/'camera/rtl/imx477_av1_stream.sv').read_text():
        raise ValueError('Unexpected standalone encoder')
    if target == 'scu200':
        dual = (stage/'dual.txt').exists()
        command, magic = (("32'h386d6163", "32'h38525043") if dual else
                          ("32'h376d6163", "32'h37525043"))
        for file, tag in (('stream_platform.sv', command),
                          ('pcie_queued_codec_transport.sv', command),
                          ('stream_pair.sv', magic)):
            if tag not in (stage/'platform'/file).read_text():
                raise ValueError(f'Expected {tag} in {file}')
        pair = (stage/'platform/stream_pair.sv').read_text()
        if encoder not in pair:
            raise ValueError('Missing AV2 AC core')
        if dual:
            if ((stage/'dual.txt').read_text().strip() != 'cam8' or
                    'su65_av1_stream encoder_av1 (' not in pair or
                    profile not in pair or "16'd64, 16'd8" not in pair or
                    not (stage/'rtl/su65_av1_stream.sv').is_file() or
                    'FIFO_WRITE_DEPTH(32768)' not in
                    (stage/'platform/imx477_av1_request.sv').read_text()):
                raise ValueError('Expected both cam8 encoders, CPR8 profile and 32,768-word FIFO')
        elif "32'd80, 16'd3, 16'd1088, 16'd1080, 16'd1920" not in pair:
            raise ValueError('Expected the AC encoder and CPR7 layout 3')
    elif (stage/'platform').exists():
        raise ValueError('Unexpected diagnostic platform')
    return target, {str(path.relative_to(stage)): digest(path) for path in files}


def routed(stage, target):
    paired = target == 'scu200'
    folder = stage/'work/vivado-prores.stream/codec' if paired else stage
    image = 'codec_shell' if paired else 'su45_camera'
    top, state, rows = parse_hierarchy(folder/'hierarchy.rpt', device=PART[target])
    if top != TOP[target] or state not in ('Routed', 'Physopt postRoute'):
        raise ValueError(f'Unexpected implementation {top} {state}')
    required = (('/scu200_pcie_i', '/user_application', '/codec_cdc',
                 '/imx477_live', '/pair/encoder') if paired else
                ('/camera/video/receiver', '/camera/ingress'))
    if (stage/'dual.txt').exists():
        required += ('/pair/encoder_av1', '/pair/encoder_av1/strips',
                     '/pair/av1_queue', '/pair/av2_queue')
    if (stage/'adaptive.txt').exists():
        required += ('/encoder/syntax/adaptive.update', '/encoder/syntax/adaptive.cost')
    for suffix in (*required, *COMMON):
        if not any(name.endswith(suffix) and used['lut'] for name, used in rows.items()):
            raise ValueError(f'Missing or empty hierarchy {suffix}')
    for block in ('worker', 'strips', 'inverse', 'writer'):
        if not any('/encoder/' in name and re.search(r'(?:[./])'+block+r'$', name)
                   and used['lut'] for name, used in rows.items()):
            raise ValueError(f'Empty AV2 quality module {block}')
    forbidden = r'lpddr|hyperram' if paired else r'lpddr|hyperram|pcie|/pair$'
    if any(re.search(forbidden, k, re.I) for k in rows):
        raise ValueError(f'Unexpected interface in {top}')
    route = route_stats(folder)
    if not route['passed']:
        raise ValueError(route)
    timing = (folder/'timing.rpt').read_text()
    for item in ('no_clock', 'unconstrained_internal_endpoints'):
        if f'checking {item} (0)' not in timing:
            raise ValueError(f'Review {item} in final timing')
    for name in ('cdc', 'methodology', 'drc'):
        if re.search(r'(?im)^(?:\|[^|]*\|\s*|CDC-\d+\s+)(?:Critical(?: Warning)?|Error)\b', (folder/f'{name}.rpt').read_text()):
            raise ValueError(f'Review {name} report')
    for name in (('bus_skew',) if paired else ('bus_skew', 'outputs_min', 'outputs_max')):
        report = (folder/f'{name}.rpt').read_text()
        if 'VIOLATED' in report or 'Slack (MET)' not in report:
            raise ValueError(f'Review {name} timing')
    clocks = re.search(r'^AV2_CODEC_CLOCK (.+)$', (folder/'route-launcher.log').read_text(), re.M)
    expected_clock = 'clk0_unbuf' if paired else 'codec_unbuffered'
    if not clocks or expected_clock not in clocks[1].split():
        raise ValueError('Missing 187.5 MHz clock check')
    version = (stage/'version.log').read_text()
    release = re.search(r'[Vv]ivado v2026\.2[^\n]*', version)
    if not release:
        raise ValueError('Expected Vivado 2026.2')
    paths = [stage/'source.sha256', stage/'version.log',
             folder/f'{image}.pdi', folder/f'{image}.ltx', folder/'route-launcher.log']
    paths.extend(folder/f'{name}.rpt' for name in (
        'hierarchy', 'timing', 'route_status', 'cdc', 'methodology', 'io', 'clocks',
        'bus_skew', 'drc'))
    if not paired:
        paths.extend(folder/f'outputs_{k}.rpt' for k in ('min', 'max'))
    if not all(path.stat().st_size for path in paths):
        raise ValueError('Missing report or image')
    hashes = {str(path.relative_to(stage)): digest(path) for path in paths}
    used = rows[top]
    modules = {k: v for k, v in rows.items() if '/encoder/' in k or '/encoder_av1/' in k or
               k.endswith((*COMMON, *required, '/camera', '/pair'))}
    result = dict(device=PART[target], top=top, state=state, route=route, used=used,
                  modules=modules, sha256=hashes, vivado=release[0], codec_mhz=187.5)
    if not paired:
        margin = {k: v-used[k] for k, v in CAPACITY.items()}
        if min(margin.values()) < 0:
            raise ValueError(f'Exceeded SU45P capacity {margin}')
        result.update(capacity=CAPACITY, margin=margin,
                      percent={k: round(100*used[k]/v, 2) for k, v in CAPACITY.items() if v})
    (stage/'resources.json').write_text(json.dumps(result, indent=2)+'\n')
    checksums = {**hashes, 'resources.json': digest(stage/'resources.json')}
    (stage/'image.sha256').write_text(''.join(f'{h}  {name}\n' for name, h in checksums.items()))
    print(PART[target], route, used)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage', type=Path)
    parser.add_argument('--paired', type=Path, help='SCU200 stage for comparison against SU45P')
    parser.add_argument('--sources-only', action='store_true', help='skip route checks')
    args = parser.parse_args()
    target, shared = inputs(args.stage)
    if args.paired:
        other, candidate = inputs(args.paired)
        if (args.paired/'dual.txt').exists():
            # The cam8 diagnostic also has an AV1 encoder. Require every
            # standalone source, every AV2 module and the entire camera RTL.
            candidate = {name: value for name, value in candidate.items()
                         if name in shared or name.startswith(('rtl/av2_', 'camera/rtl/'))}
        if target != 'su45' or other != 'scu200' or shared != candidate:
            raise ValueError('Expected paired SU45P/SCU200 stages with identical encoder and camera')
        (args.stage/'shared.json').write_text(json.dumps(shared, indent=2)+'\n')
        print(f'AV2_SHARED_PASS files={len(shared)}')
    if not args.sources_only:
        routed(args.stage, target)
        if args.paired:
            routed(args.paired, other)
