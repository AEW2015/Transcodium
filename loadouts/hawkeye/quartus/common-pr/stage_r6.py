#!/usr/bin/env python3
"""Stage and replay the Common R6 Bank A and PCIe timing changes."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
from runpy import run_path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from common_pr_place_guard import verify_placement
from prepare import RECIPE, REPOSITORY, checked_source, digest, manifest, materialize


PARENT = 'v20-r5'
PROJECT = 'hawkeye_prores_av1_fit'
MAILBOX = 'hawkeye_native_dma_mailbox.sv'
EMIF = 'prepared/emif/hawkeye_emif_batch.sv'
DONORS = {94: 'FF_X19_Y35_N44', 106: 'FF_X11_Y18_N34', 98: 'FF_X11_Y17_N10'}
CAPTURES = {140: 11, 106: 12, 98: 13, 94: 14}


def replace(text, before, after):
    if text.count(before) != 1:
        raise ValueError(f'Expected one occurrence of {before!r}')
    return text.replace(before, after)


def mailbox_candidate(text):
    text = replace(text, 'logic [10:0] rx_sample_single;', 'logic [14:0] rx_sample_single;')
    for before, after in (
        ('rx_sample[155:137],', 'rx_sample[155:141], rx_sample_single[11], rx_sample[139:137],'),
        ('rx_sample[106:104],', 'rx_sample_single[12], rx_sample[105:104],'),
        ('rx_sample[100:0]\n', 'rx_sample[100:99], rx_sample_single[13], rx_sample[97:95],\n'
                               '        rx_sample_single[14], rx_sample[93:0]\n'),
        ('            rx_data[107],', '            rx_data[94], rx_data[98], rx_data[106], rx_data[140], rx_data[107],'),
        ('rx_sample[155:137] <= rx_data[155:137];',
         'rx_sample[155:141] <= rx_data[155:141];\n        rx_sample[139:137] <= rx_data[139:137];'),
        ('rx_sample[106:104] <= rx_data[106:104];', 'rx_sample[105:104] <= rx_data[105:104];'),
        ('rx_sample[100:0] <= rx_data[100:0];', 'rx_sample[100:99] <= rx_data[100:99];\n'
                                               '        rx_sample[97:95] <= rx_data[97:95];\n'
                                               '        rx_sample[93:0] <= rx_data[93:0];'),
    ):
        text = replace(text, before, after)
    return text


def emif_candidate(text):
    return replace(text, 'if (MEM_WIDTH == 512) begin : bank_b_verify',
                   'if (MEM_WIDTH == 512 || MEM_WIDTH == 256) begin : bank_b_verify')


def stage(assets, destination):
    profile = manifest()['profiles'][PARENT]
    requirement = profile['placement_guard']
    expected = dict(requirement['required'])
    additions = []
    for bit, index in CAPTURES.items():
        target = f'pcie|application|rx_sample_single[{index}]'
        additions.append(f'set_instance_assignment -name PERIPHERY_TO_CORE_PLACEMENT_AND_ROUTING_OPTIMIZATION ON -to {{{target}}} -entity {PROJECT}\n')
        if bit in DONORS:
            expected[target] = DONORS[bit]
            additions.append(f'set_location_assignment {DONORS[bit]} -to {{{target}}}\n')

    destination = destination.absolute()
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='.hawkeye-r6-', dir=destination.parent) as temp:
        project = Path(temp) / 'project'
        materialize(PARENT, assets, project, geometry_1440=True)
        source_hashes = {}
        for name, transform in ((MAILBOX, mailbox_candidate), (EMIF, emif_candidate)):
            source = project / name
            source.write_text(transform(source.read_text()))
            source_hashes[name] = digest(source)
        identity = {
            'parent_base_id': profile['base_id'], 'source_sha256': source_hashes,
            'qsf_additions_sha256': sha256(''.join(additions).encode()).hexdigest(),
        }
        base_id = sha256(json.dumps(identity, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
        top = project / f'{PROJECT}.sv'
        top.write_text(replace(top.read_text(), "256'h" + profile['base_id'], "256'h" + base_id))

        receipt = project / 'preparation.json'
        record = json.loads(receipt.read_text())
        record.update(profile='v20-r6', expected_base_id=base_id, base_id_preimage=identity,
                      top_sha256=digest(top), pcie_capture_sites=DONORS)
        for revision, properties in record['revisions'].items():
            qsf = project / f'{revision}.qsf'
            text = qsf.read_text()
            for bit in CAPTURES:
                if f'{{pcie|application|rx_sample[{bit}]}}' in text:
                    raise ValueError(f'Parent {revision} explicitly assigned the moved RX{bit}')
            text += ''.join(additions)
            properties['verified_capture_placements'] = verify_placement(
                text, expected, requirement['reserved_codec_rectangles'])
            qsf.write_text(text)
            properties['qsf_sha256'] = digest(qsf)
        receipt.write_text(json.dumps(record, indent=2) + '\n')
        project.rename(destination)
    print(base_id)


def replay(project, output, verilator):
    hawkeye = RECIPE.parents[1]
    profile = manifest()['profiles'][PARENT]

    def source(name):
        return checked_source(profile['project_files'][name], REPOSITORY)

    record = json.loads((project / 'preparation.json').read_text())
    if record['profile'] != 'v20-r6' or record['base_id_preimage']['parent_base_id'] != profile['base_id']:
        raise ValueError('Candidate preparation differs from Common R6')
    for name, transform in ((MAILBOX, mailbox_candidate), (EMIF, emif_candidate)):
        actual = project / name
        if (transform(source(name).read_text()) != actual.read_text()
                or digest(actual) != record['base_id_preimage']['source_sha256'][name]):
            raise ValueError(f'Candidate RTL differs for {name}')
    tool = Path(shutil.which(verilator) or verilator).resolve(strict=True)
    environment = run_path(str(hawkeye / 'tests/hevc-native-replay/replay.py'))['verilator_environment'](tool)
    output.mkdir(parents=True)
    bench = output / 'r6_capture_tb.sv'
    tb = (RECIPE / 'tests/v20_r5_capture_equivalence_tb.sv').read_text()
    bench.write_text(replace(tb, '        $finish;\n', '''        // The packet replay has finished and the link is down. Walk every
        // capture input to check bits that the original traffic never toggles.
        for (int bit_index = 0; bit_index < 160; bit_index++) begin
            @(negedge clk);
            rx_valid = 0;
            rx_data = 256'd1 << bit_index;
            @(posedge clk);
            #0.2;
            if (trial.packet_sample !== rx_data[159:0] ||
                baseline.packet_sample !== rx_data[159:0])
                $fatal(1,"capture input %0d changed", bit_index);
        end
        $display("V20_CAPTURE_ALL_INPUTS_WALK=160");
        $finish;
'''))
    baseline = output / 'reference.sv'
    baseline.write_text(replace(source(MAILBOX).read_text(), 'module hawkeye_native_dma_mailbox (',
                                'module hawkeye_native_dma_mailbox_v19 ('))
    with (output / 'pcie-compile.log').open('wb') as log:
        subprocess.run([tool, '--binary', '--timing', '--assert', '-j', '1', '-Wno-fatal', '-DHAWKEYE_DMA_SG=1',
                        '--top-module', 'v20_capture_equivalence_tb', '--Mdir', output / 'pcie-obj',
                        bench, baseline, project / MAILBOX, source('prepared/pcie/native_sg_writer.sv')],
                       env=environment, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=180)
    transcript = output / 'pcie.log'
    with transcript.open('wb') as log:
        subprocess.run([output / 'pcie-obj/Vv20_capture_equivalence_tb'], stdout=log, stderr=subprocess.STDOUT,
                       timeout=30, check=True)
    pcie = [line for line in transcript.read_text().splitlines() if line.startswith('V20_')]
    if (len(pcie) != 4 or pcie[-1] != 'V20_CAPTURE_ALL_INPUTS_WALK=160'
            or not all(token in pcie[1] for token in ('8260', '18150', '608', '514'))):
        raise ValueError('R6 PCIe regression coverage differs')

    test = run_path(str(hawkeye / 'tests/prores-lt-functional/p1-readback/run.py'))
    emif_bench = output / 'emif_tb.sv'
    emif_bench.write_text(test['make_directed'](test['TESTBENCH'].read_text()))
    support = [source(name) for name in test['SUPPORT']]
    old, old_trace = test['run_model'](tool, environment, output / 'emif-r5', emif_bench, source(EMIF), support, build_jobs=1)
    new, new_trace = test['run_model'](tool, environment, output / 'emif-r6', emif_bench, project / EMIF, support, build_jobs=1)
    profiles = []
    for width, interleave in sorted(old):
        key = width, interleave
        if new[key] != old[key] + (width == 256) or (width == 512 and old_trace[key] != new_trace[key]):
            raise ValueError(f'Unexpected EMIF timing for {key}')
        responses = {}
        for label, valid, payload in (('reads', 4, 3), ('writes', 5, 2)):
            matched = test['response_sequence'](new_trace[key], valid, payload)
            if not matched or matched != test['response_sequence'](old_trace[key], valid, payload):
                raise ValueError(f'EMIF {label} changed for {key}')
            responses[label] = len(matched)
        profiles.append({'native_width': width, 'interleave': bool(interleave), **responses,
                         'old_last_native_r_to_first_b_cycles': old[key], 'new_last_native_r_to_first_b_cycles': new[key]})
    proof = {'base_id': record['expected_base_id'], 'source_sha256': record['base_id_preimage']['source_sha256'],
             'pcie_bench_sha256': digest(bench), 'emif_bench_sha256': digest(emif_bench),
             'pcie': pcie, 'emif': profiles, 'routed_timing_pass': False, 'hardware_run': False}
    (output / 'result.json').write_text(json.dumps(proof, indent=2) + '\n')
    print(output / 'result.json')


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action', required=True)
    prepare = commands.add_parser('stage')
    prepare.add_argument('assets', type=Path)
    prepare.add_argument('destination', type=Path)
    run = commands.add_parser('replay')
    run.add_argument('project', type=Path)
    run.add_argument('output', type=Path)
    run.add_argument('--verilator', default='verilator')
    args = parser.parse_args()
    if args.action == 'stage':
        stage(args.assets, args.destination)
    else:
        replay(args.project.resolve(), args.output.resolve(), args.verilator)
