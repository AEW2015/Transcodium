"""Extract disjoint mapped block counts for the selected CertusPro-NX routes.

Run python3 -B pilot/paper/figures/usage.py from fpv800. The four columns
are LUT4, slice registers, embedded RAMs and large RAMs. The hierarchy is
from the Radiant mapper. PAR independently supplies whole-device totals.
"""
from hashlib import sha256
import json
from pathlib import Path
import re

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
IMPL = Path('certuspro-nx/impl')
HRR = ('LUT4', 'PFUREG', 'EBR', 'LRAM')
MRP = ('LUT4s', 'SLICE registers', 'Block RAMs', 'Large RAMs')
PAR = ('LUT', 'REG', 'EBR', 'LRAM')
TOP = 'bridge_top_x4'
ENC = TOP + '/application/wide.fast.engine/encode/encoders'


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def hierarchy(report):
    """Keep each instance's inclusive cell counts, excluding submodule tables."""
    cells = {}
    for section in report.split('Instance path: ')[1:]:
        path = section.splitlines()[0].strip()
        check(path not in cells, f'duplicate instance {path}')
        area = section.split('SUB MODULES', 1)[0]
        pairs = re.findall(r'^\s*(LUT4|PFUREG|EBR|LRAM)\s+(\d+)\s+[\d.]+\s*$', area, re.M)
        counts = dict(pairs)
        check(len(counts) == len(pairs), f'duplicate resource in {path}')
        cells[path] = [int(counts.get(key, 0)) for key in HRR]
    return cells


def group_paths(arch):
    """Signed sums of inclusive instances. Never add protected aliases twice."""
    lane, memory = ENC + '/lane', ENC + '/memory'
    worker, math = lane + '/encoder/worker', lane + '/arithmetic'
    queue, syntax = lane + '/encoder/queue', lane + '/encoder/syntax'
    cache = memory + '/cache'
    ddr = [TOP + '/u_lpddr4_mc', TOP + '/u_apb_init_debug'] if arch == 'H' else []
    return {
        'platform': {TOP: 1, ENC: -1, **{p: -1 for p in ddr}},
        'source': {ENC: 1, lane: -1, memory: -1},
        'worker': {worker: 1},
        'math': {math: 1},
        'syntax': {queue: 1, syntax: 1},
        'control': {lane: 1, worker: -1, math: -1, queue: -1, syntax: -1},
        'cache': {cache: 1},
        'backing': {memory: 1, cache: -1},
        'ddr': {p: 1 for p in ddr},
    }


def extract(arch, run, expected):
    route = Path(arch)/'build'/run
    mapped = route.parent/'map_radio'/IMPL
    sources = {}

    def read(p, digest=None, binary=False):
        raw = (ROOT/p).read_bytes()
        actual = sha256(raw).hexdigest()
        check(digest is None or digest == actual, f'{p} checksum')
        sources[p.as_posix()] = actual
        return actual if binary else raw.decode()

    audit = json.loads(read(route/'audit.json'))
    check(audit['status'] == 'PASS_IN_SCOPE' and not audit['issues'], f'{route} audit')
    meta = audit['map']
    check(meta['device']['Device'] == 'LFCPNX-100', f'{route} device')
    # The archived route input and the database beside the hierarchy report
    # must both match the exact database recorded at sign-off.
    for parent in (mapped, route/IMPL):
        read(parent/'dual_impl_map.udb', meta['map_udb_sha256'], binary=True)
    mrp = read(mapped/'dual_impl.mrp', meta['mrp_sha256'])
    cells = hierarchy(read(mapped/'dual_impl_map.hrr'))
    hashes = audit['route']['hashes']
    par = read(route/'routed.par', hashes.get('routed.par'))
    log = read(route/'par.log', hashes['par.log'])
    use, capacity = [], []
    for label, key in zip(MRP, PAR):
        pattern = r'Number of ' + label.replace(' ', r'\s+') + r':\s+(\d+) out of (\d+)'
        (match,) = re.findall(pattern, mrp)
        used, cap = map(int, match)
        check(meta['resources'][label] == {'used': used, 'capacity': cap}, f'{arch} map {label}')
        for report in (par, log):
            counts = re.findall(rf'^\s*{key}\s+(\d+)/(\d+)\s+\d+% used', report, re.M)
            check(counts and set(counts) == {match}, f'{arch} PAR {key}')
        use.append(used)
        capacity.append(cap)
    check(use == expected == cells[TOP], f'{arch} hierarchy root {cells[TOP]} vs map {use}')
    groups = group_paths(arch)
    blocks = {}
    for name, terms in groups.items():
        vec = [sum(coeff*cells[p][i] for p, coeff in terms.items()) for i in range(4)]
        check(min(vec) >= 0, f'{arch} negative count in {name}')
        blocks[name] = vec
    check([sum(v) for v in zip(*blocks.values())] == use, f'{arch} block totals')
    check(cells[ENC + '/source'][0] <= blocks['source'][0], f'{arch} source ring')
    if arch == 'F':
        check(blocks['backing'] == cells[ENC + '/memory/backing'], 'F backing hierarchy')
    return dict(blocks=blocks, use=use, capacity=capacity, sources=sources,
                route=route.as_posix(), groups=groups)


if __name__ == '__main__':
    data = {
        'F': extract('F', 'radio7', [34013, 24097, 199, 5]),
        'H': extract('H', 'radio3', [46032, 34349, 148, 1]),
    }
    check(data['F']['capacity'] == data['H']['capacity'] == [79872, 79872, 208, 7], 'capacity')
    (HERE/'utilization.json').write_text(json.dumps(data, indent=2) + '\n')
    for a, row in data.items():
        print(a, row['route'], row['use'], 'of', row['capacity'])
