#!/usr/bin/env python3
"""Check a new radio build against the F7 or H3 physical release.

Usage: python3 verify.py F|H MAP [ROUTE] [--final] [--regenerated]
No tool invocation or writes. The builder must separately validate the IP
configuration and wrapper interfaces before permitting --regenerated.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

REFERENCE = Path(__file__).with_name('signatures.json')
IMPL = Path('certuspro-nx/impl')
DB = IMPL/'dual_impl_map.udb'
VERSION = 'Radiant Software (64-bit) 2026.1.0.37.0'
GRADE = '9_High-Performance_1.0V'
TIMING = ('timing -dump_cdc -dump_uncovered -sethld -v 30 -u 30 -endpoints 100000 '
          f'-nperend 1 -sp {GRADE} -hsp m -rpt routed.twr routed.udb')
CORNERS = [('Setup', GRADE, '100'), ('Setup', GRADE, '-40'), ('Hold', 'm', '-40')]
DATE = r'[A-Z][a-z]{2} [A-Z][a-z]{2} [ 0-9][0-9] \d\d:\d\d:\d\d \d{4}'


def require(ok, message):
    if not ok:
        raise ValueError(message)


def equal(actual, expected, name):
    if actual != expected:
        if isinstance(expected, dict) and isinstance(actual, dict):
            for key in sorted(expected.keys() | actual.keys()):
                require(key in expected and key in actual, f'{name}: unexpected or absent {key}')
                equal(actual[key], expected[key], f'{name}.{key}')
        raise ValueError(f'{name}: expected {expected!r}, found {actual!r}')


def digest(data):
    return hashlib.sha256(data).hexdigest()


def file_hash(p):
    require(p.is_file() and p.stat().st_size, f'absent or empty {p}')
    return digest(p.read_bytes())


def one(pattern, text):
    found = re.findall(pattern, text, re.M)
    require(len(found) == 1, f'expected one match for {pattern!r}, found {len(found)}')
    return found[0]


def rows_signature(rows):
    # Preserve duplicate rows. Ignore whitespace and ordering of equivalent rows.
    keys = sorted(' '.join(row.split()) for row in rows if row.strip())
    return dict(rows=len(keys), sha256=digest('\n'.join(keys).encode()))


def report_signature(text):
    # PAD repeats the generation date in its footer.
    lines = text.splitlines()
    dates = [i for i, row in enumerate(lines) if re.fullmatch(DATE, row.strip())]
    require(len(dates) == (2 if text.startswith('PAD') else 1) and dates[0] < 12, 'missing or unexpected report date')
    for i in reversed(dates):
        del lines[i]
    return digest('\n'.join(row.rstrip() for row in lines).encode())


def input_hashes(m):
    files = {}
    for row in (m/'inputs.sha256').read_text().splitlines():
        match = re.fullmatch(r'([0-9a-f]{64})  (map\.tcl|inputs/[\w.]+)', row)
        require(match is not None, f'bad manifest row {row!r}')
        value, name = match.groups()
        require(name not in files, f'duplicate input {name}')
        files[name] = file_hash(m/name)
        equal(files[name], value, name)
    equal(set(files), {'map.tcl'} | {'inputs/'+p.name for p in (m/'inputs').iterdir()}, 'input list')
    return files


def check_inputs(a, m, ref, regenerate):
    inputs = input_hashes(m)
    equal(sorted(inputs), sorted(ref), 'source inventory')
    allowed = {'inputs/pcie_ep.sv'}
    if a == 'H':
        allowed.add('inputs/lpddr4_mc.sv')
    changed = {name: value for name, value in inputs.items() if ref[name] != value}
    require(not changed or (regenerate and changed.keys() <= allowed),
            'unexpected source differences: ' + ', '.join(changed))
    return dict(files=len(inputs), manifest_sha256=file_hash(m/'inputs.sha256'),
                regenerated_sha256=changed)


def map_signature(a, m):
    log = (m/'build.log').read_text()
    impl = m/IMPL
    mrp = (impl/'dual_impl.mrp').read_text()
    require(VERSION in mrp and VERSION in log and 'X-2025.09LR-SP1' in log, 'map tool versions')
    for label in ('SYNTHESIS_PASS', 'MAP_PASS'):
        one('^'+label+' certuspro-nx$', log)
    for field, value in [('Design','bridge_top_x4'), ('Family','LFCPNX'), ('Device','LFCPNX-100'),
                         ('Package','LFG672'), ('Performance Grade',GRADE)]:
        equal(one(r'^'+field+r':\s*(\S+)', mrp), value, field)
    require(' -oc Industrial ' in log and ' -hierrpt' in log, 'unexpected physical options')
    for text in (log, mrp):
        for kind in ('errors', 'criticals'):
            equal(one(r'^\s*Number of '+kind+r':\s*(\d+)', text), '0', 'map '+kind)
    drops = [int(s) for s in re.findall(r'Total number of constraints dropped:\s*(\d+)', log)]
    equal(drops, [0, 2 if a == 'H' else 0], 'postsyn/map constraint drops')
    equal(int(one(r'Total number of constraints dropped:\s*(\d+)', mrp)), drops[1], 'MRP drops')
    netlist = impl/'dual_impl.vm'
    require(netlist.stat().st_size > 0, 'empty Synplify netlist')
    if a == 'H':
        # Two known drops concern only an unused PLL output in the controller.
        path = 'u_lpddr4_mc/lscc_lpddr4_mc_inst/u_lp4mem/u_pll/gen_no_refclk_mon.u_PLL.PLL_inst'
        dropped = one(r'Dropped constraints are:\s*([^\n]+)\n\s*([^\n]+)', log)
        equal([s.strip() for s in dropped], [
            'create_generated_clock -name {clkop_o} -source [get_pins '+path+
            '/REFCK] -divide_by 1 [get_pins '+path+'/CLKOP]',
            'set_clock_uncertainty -setup 0.25 [get_clocks clkop_o]'], 'dropped constraints')
        with netlist.open() as f:
            refs = [line.strip() for line in f if 'clkop_o' in line]
        equal(refs, ['wire clkop_o ;', '.CLKOP(clkop_o),'], 'unused controller PLL output')
    fields = {'LUT':'LUT4s', 'REG':r'SLICE\s+registers', 'EBR':'Block RAMs', 'LRAM':'Large RAMs',
              'MULT18':r'Multipliers \(18x18\)', 'ACC54':'54-bit Accumulators'}
    utilization = {k: list(map(int, one(r'Number of '+field+r':\s*(\d+) out of (\d+)', mrp)))
                   for k, field in fields.items()}
    hrr = (impl/'dual_impl_map.hrr').read_text()
    root = hrr.split('SUB MODULES', 1)[0]
    require('Instance path: bridge_top_x4\n' in root, 'unexpected hierarchy')
    for key, (used, _) in utilization.items():
        cell = {'LUT':'LUT4','REG':'PFUREG'}.get(key, key)
        equal(float(one(r'^\s*'+cell+r'\s+([\d.]+)\s+', root)), used, key)
    warn = [re.sub(r' - map: .*/inputs/', ' - map: inputs/', row)
            for row in log.splitlines() if re.match(r'^(WARNING|ERROR|CRITICAL) <\d+> - map:',row)]
    return dict(utilization=utilization, hierarchy=rows_signature(hrr.splitlines()),
                drops=drops, map_messages=rows_signature(warn),
                checksums={n:one('^Checksum -- '+n+r': (\w+)',log) for n in ('postsyn','map')})


def par_signature(a, text, utilization):
    seed = {'F':7, 'H':3}[a]
    require(VERSION in text, 'unexpected PAR version')
    cmd = ' '.join(one(r'Command Line:\s*(par .*?routed\.udb)', ' '.join(text.replace('\\\n',' ').splitlines())).split())
    equal(cmd, f'par -w -t {seed} -hos -cores 2 -hsp m {DB} routed.udb', 'PAR invocation')
    one(r'^par done!$', text)
    for item, value in [('Number of errors','0'), ('Number of unrouted conns','0'), ('Run status','Completed')]:
        equal(one('^PAR_SUMMARY::'+item+r' = (\S+)',text), value, item)
    equal(one(r'Total number of constraints dropped:\s*(\d+)', text), '0', 'PAR drops')
    for key in ('LUT','REG','EBR','LRAM'):
        found = re.findall(r'^\s*'+key+r'\s+(\d+)/(\d+)\s+\d+% used',text,re.M)
        equal([list(map(int, values)) for values in found], [utilization[key]]*2, key)
    notices = re.findall(r'^(?:WARNING|ERROR|CRITICAL) <.*$',text,re.M)
    return dict(seed=seed, constraints=int(one(r'Total number of constraints:\s*(\d+)',text)),
                checksums={n:one('^Checksum -- '+n+r': (\w+)',text) for n in ('place','route')},
                messages=rows_signature(notices))


def timing_signature(r):
    timing = (r/'timing.log').read_text()
    twr = (r/'routed.twr').read_text()
    require(VERSION in twr and TIMING in timing, 'timing version or invocation')
    equal(one(r'^Command line:\s*(timing .+)$',twr).strip(), TIMING, 'TWR command')
    require(re.search(r'^1\.5  Combinational Loop\s+=+\s+None\b',twr,re.M), 'combinational loop')
    require(not re.search(r'\b[1-9]\d*\s+MPW Errors?',twr), 'pulse width failure')
    coverage = float(one(r'^Constraint Coverage:\s+([\d.]+)%',twr))
    counts = list(map(int, one(r'Connections ignored\s+(\d+)\s+counted\s+(\d+)\s+covered\s+(\d+)',timing)))
    _, counted, covered = counts
    uncovered = rows_signature((r/'uncoveredConn.log').read_text().splitlines())
    cdc = rows_signature((r/'cdcRegisters.log').read_text().splitlines())
    equal(counted-covered, uncovered['rows'], 'uncovered count')
    require(counted > 0 and abs(100*covered/counted-coverage)<.000101, 'timing coverage')
    reports = re.findall(r'^\s*(Setup|Hold) at Speed Grade (\S+) Corner at (-?\d+) Degrees\s+'
                         r'Timing Errors:\s+(\d+) endpoints;\s+Total Negative Slack:\s+(-?[.\d]+) ns',twr,re.M)
    equal([row[:3] for row in reports], CORNERS, 'timing corners')
    require(all(int(row[3]) == 0 and float(row[4]) == 0 for row in reports), 'STA errors or TNS')
    bodies = re.split(r'^\d+\.\d+\s+Endpoint slacks\s*$',twr,flags=re.M)[1:]
    equal(len(bodies), 3, 'expanded endpoint tables')
    corners = {}
    for name, section in zip(('setup_hot','setup_cold','hold_cold'),bodies):
        table = re.split(r'^\d+\.\d+\s+Detailed Report\s*$',section,maxsplit=1,flags=re.M)[0]
        count = int(one(r'Listing\s+(\d+)\s+End Points',table))
        values = re.findall(r'\|\s*(-?[\d.]+) ns\s*$',table,re.M)
        equal(len(values),count,name+' endpoints')
        worst = min(map(float,values))
        require(count>100 and worst>=0, f'{name}: incomplete or negative endpoint slack')
        corners[name] = dict(rows=count, slack_ns=worst)
    # This covers path identities, arc delays, constraints, unclocked endpoints
    # and every expanded endpoint. Only the report generation time is omitted.
    return dict(coverage_pct=coverage, ignored=counts[0], counted=counted, covered=covered,
                uncovered=uncovered, cdc_registers=cdc, corners=corners,
                timing_report_sha256=report_signature(twr))


def route_signature(a, r, utilization):
    par = par_signature(a, (r/'routed.par').read_text(), utilization)
    equal(par_signature(a, (r/'par.log').read_text(), utilization), par, 'PAR log')
    return dict(par=par, pads_sha256=report_signature((r/'routed.pad').read_text()),
                timing=timing_signature(r))


def bit_signature(r):
    drc = (r/'drc.log').read_text()
    log = (r/'bitgen.log').read_text()
    require(VERSION in drc and VERSION in log, 'DRC or bitgen version')
    one(r'^drc returned with no errors or warnings$', drc)
    one(r'^DRC detected 0 errors and 0 warnings\.$', log)
    one(r'^Bitstream generation complete!$', log)
    equal(one(r'Total number of constraints dropped:\s*(\d+)', log), '0', 'bitgen constraint drops')
    data = (r/'routed.bit').read_bytes()
    require(data.startswith(b'LSCC\xff\x00'), 'unexpected Lattice bitstream header')
    marker = re.search(rb'\x00Bitstream CRC: 0x[0-9a-fA-F]{4}\x00',data[:512])
    require(marker is not None, 'missing Radiant bitstream header terminator')
    header, payload = data[:marker.end()], data[marker.end():]
    stamp = re.search(rb'\x00Date: ('+DATE.encode()+rb')\x00',header)
    require(stamp is not None and header.count(b'\x00Date: ')==1, 'unexpected generation date field')
    # Compare the rest of the header, including CRC, verbatim. No file is changed.
    return dict(bytes=len(data), sha256=digest(data), payload_sha256=digest(payload),
                header_except_date_sha256=digest(header[:stamp.start(1)]+header[stamp.end(1):]),
                date=stamp[1].decode())


def compare_bit(actual, expected):
    result = dict(actual, reference_sha256=expected['sha256'],
                  byte_identical=actual['sha256'] == expected['sha256'],
                  payload_identical=actual['payload_sha256'] == expected['payload_sha256'])
    for key in ('bytes', 'payload_sha256', 'header_except_date_sha256'):
        equal(actual[key], expected[key], f'bitstream {key} (actual SHA256 {actual["sha256"]})')
    result['date_only_difference'] = not result['byte_identical']
    equal(result['date_only_difference'], actual['date'] != expected['date'], 'bitstream generation date')
    return result


def verify(args):
    a, m, r = args.arch, args.map_dir.resolve(strict=True), args.route_dir
    equal(file_hash(REFERENCE), 'a23cf12b8e0339c137ab40643820d79222f72dd8f372e33b723e7f7809fa6d36',
          'release signatures')
    ref = json.loads(REFERENCE.read_text())[a]
    inputs = check_inputs(a, m, ref['inputs'], args.regenerated)
    mapped = map_signature(a, m)
    # Synplify includes fresh timestamps and generated protected data in the
    # intermediate VM file. Record the postsyn value but require an exact
    # match after mapping, including the hardware checksum and hierarchy.
    def stable_map(d):
        return dict(d, checksums={'map':d['checksums']['map']})
    equal(stable_map(mapped), stable_map(ref['map']), 'map')
    mapped['postsyn_matches_original'] = mapped['checksums']['postsyn'] == ref['map']['checksums']['postsyn']
    result = dict(arch=a, stage='map', inputs=inputs, map=mapped, map_udb_sha256=file_hash(m/DB))
    if r is not None:
        r = r.resolve(strict=True)
        equal(file_hash(r/DB), result['map_udb_sha256'], 'PAR input database')
        result['routed_udb_sha256'] = file_hash(r/'routed.udb')
        result['route'] = route_signature(a, r, mapped['utilization'])
        equal(result['route'], ref['route'], 'route')
        result['stage'] = 'timing'
        if args.final:
            result['bit'] = compare_bit(bit_signature(r), ref['bit'])
            result['stage'] = 'bitgen'
    result['status'] = 'PASS'
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('arch', choices=('F','H'))
    parser.add_argument('map_dir', type=Path)
    parser.add_argument('route_dir', nargs='?', type=Path)
    parser.add_argument('--final', action='store_true', help='require DRC and compare the configuration bytes')
    parser.add_argument('--regenerated', action='store_true',
                        help='allow regenerated PCIe/LPDDR4 sources after IP validation by the builder')
    args = parser.parse_args()
    if args.final and args.route_dir is None:
        parser.error('--final requires a route directory')
    try:
        report = verify(args)
    except (OSError, ValueError, KeyError) as exc:
        print(json.dumps(dict(arch=args.arch, status='FAIL', error=str(exc))))
        return 1
    print(json.dumps(report, indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())
