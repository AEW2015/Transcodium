#!/usr/bin/env python3
"""Stage the SCU200 Rev B replay shell and the tested adaptive Q128 dual codec."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sys

HERE = Path(__file__).resolve().parent
PORTS = HERE.parents[3]
CAMERA = PORTS.parent
SOURCE = CAMERA.parents[1]
sys.path.insert(0, str(HERE.parent))
from drone_profiles import TUNED, FIXED, profile_id
# Include only the shared PCIe, LPDDR and reset logic. The simulation probe
# already contains its own versions of several rtl/common AV1 modules.
TRANSPORT = """
axi_video_dual bytes_packet cam5_overlap_control codec_clock_bridge
codec_descriptor_queue codec_stream_slots compressed_input_slots
compressed_result_slots lpddr_calibration_gate packet_bytes packet_codec_ingress
packet_ddr_buffer packet_dma_read_rc packet_dma_read_window pcie_packet_dma_rx128
pcie_queued_codec_transport queued_codec_bar queued_codec_cq_cc
queued_packet_requester queued_packet_telemetry result_pair_packet
""".split()


def replace(path, before, after, count=1):
    src = path.read_text()
    if src.count(before) != count:
        raise ValueError(f"Unexpected {path.name} near {before!r}")
    path.write_text(src.replace(before, after))


def integrate(v):
    # The DMA4 replay variant has a 288-bit stream and no codec AXI master.
    # Reuse its calibration gate, reset path, CDC, endpoint tags and pinout.
    full = v / 'full_shell.tcl'
    bd = v / 'lpddr_interface.tcl'
    for file in full, bd:
        replace(file, 'av1-replay-dma4', 'av1-replay-dma4 cam8-yuy8', 2)
    # Build the hard IP before importing the board-tagged preset, as for
    # the existing 125 MHz endpoint. Limit synthesis workers in the same way.
    replace(full, '$variant eq "prores-av1-full" && [info exists ::env(SCU200_IMX477_SOURCE)]',
            '$variant eq "cam8-yuy8"')
    replace(full, 'if {$camera_av1 || $raw_replay}', 'if {$camera_av1 || $raw_replay || $replay}')
    replace(bd, '($hevc_viewport || $picture_fence) ? 187.5',
            '($hevc_viewport || $picture_fence || $replay) ? 187.5')
    replace(bd, '[glob $rtl/$profile/*.sv]', '[glob $rtl/drone/*.sv]')
    replace(bd, 'set_property CONFIG.INPUT_FOURCC 829584993 $mover',
            'source $platform/yuy8.tcl')
    replace(bd, 'set existing [get_property CONFIG.NUM_SI $smart]',
            'source $platform/compact_shell.tcl\nset existing 0')
    replace(bd, 'foreach n {0 1} {', 'foreach n {0} {')
    replace(bd, 'if {$pair_wide} {\n    set_property CONFIG.RESULT_WIDTH 68 $cdc',
            'if {$pair_wide || $replay} {\n    set_property CONFIG.RESULT_WIDTH 68 $cdc')
    replace(bd, 'set codec_ref av1_backend_replay', 'set codec_ref cam8_yuy8')
    replace(bd, '\nsave_bd_design', '\ncheck_yuy8_bd $mover $cdc $codec $clock_wizard\nsave_bd_design')
    verify = v / 'verify_full_shell.tcl'
    replace(verify, '''    if {[llength [get_cells -quiet -hier -filter {REF_NAME == av1_backend_replay || ORIG_REF_NAME == av1_backend_replay}]] != 1} {
        error "Missing routed AV1 replay endpoint"
    }''', '    check_yuy8_route')
    replace(verify, 'if {$variant in {prores-av1-fixed prores-av1-full}} {report_methodology',
            'if {$variant in {cam8-yuy8 prores-av1-fixed prores-av1-full}} {report_methodology')


def stage(probe, out, event_pilot=False):
    config = json.loads((probe / 'config.json').read_text())
    if event_pilot:
        if config.get('profile_select') != 'independent_av1_av2':
            raise ValueError('Need the independent simulator from profiles/final/stage.sh')
        config['profile_select'] = 'fixed_av1_event_av2_pilot'
    tag = profile_id(config)
    if (tag == FIXED) != event_pilot:
        raise ValueError('Use --event-pilot on the independent simulation stage')
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise ValueError('Use a new or empty staging directory')
    v = out / 'vivado'
    rtl = out / 'rtl/drone'
    common = out / 'rtl/common'
    common.mkdir(parents=True)
    rtl.mkdir()
    for name in TRANSPORT:
        shutil.copyfile(SOURCE / f'rtl/common/{name}.sv', common / f'{name}.sv')
    for file in [*sorted((probe / 'rtl').glob('*.sv')), probe / 'platform/stream_pair.sv',
                 probe / 'camera/rtl/imx477_av1_source.sv', *sorted((HERE.parent / 'rtl').glob('*.sv'))]:
        dest = rtl / file.name
        if dest.exists():
            raise ValueError(f'Duplicate source {file.name}')
        shutil.copyfile(file, dest)
    for name in ['cam8_yuy8', 'av2_adaptive', 'av2_stream', 'su65_av1_stream', 'generated_dct']:
        if not (rtl / f'{name}.sv').is_file():
            raise ValueError(f'Missing {name}.sv')
    replace(rtl / 'stream_pair.sv', "32'h80380650", f"32'h{tag:08x}")
    if event_pilot:
        # request_event[0] controls AV1, [1] controls AV2. Both synchronize
        # before the first accepted planar word. No host ABI flag is needed.
        shutil.copyfile(probe.parent/'rtl/profile_select.sv', rtl/'profile_select.sv')
        replace(rtl/'cam8_yuy8.sv', 'stream_pair pair (.pattern(',
                "stream_pair pair (.request_event(2'b01), .active_event(), .pattern(")
        (out/'config.json').write_text(json.dumps(config, indent=2)+'\n')
    else:
        shutil.copyfile(probe / 'config.json', out / 'config.json')
    v.mkdir()
    for name in ('preset.tcl', 'full_shell.tcl', 'lpddr_interface.tcl', 'verify_full_shell.tcl',
                 'wire_full_shell.py', 'codec_clock_bridge.xdc', 'lpddr_calibration_gate.xdc',
                 'imx477_synth_pre.tcl'):
        shutil.copyfile(SOURCE / 'vivado' / name, v / name)
    shutil.copytree(SOURCE / 'vivado/pcie', v / 'pcie')
    shutil.copyfile(PORTS / 'compact_shell.tcl', v / 'compact_shell.tcl')
    for name in ('build.sh', 'yuy8.tcl'):
        shutil.copyfile(HERE / name, v / name)
    # Only the endpoint. The preset owns the differential clock, board
    # reset and memory pads. No CSI-2 or camera control pins are exported.
    xdc = (CAMERA / 'scu200-revb.xdc').read_text().splitlines(True)[:5]
    if len(xdc) != 5 or 'sys_rst_n' not in xdc[-1] or 'mipi' in ''.join(xdc):
        raise ValueError('Unexpected Rev B PCIe XDC')
    (v / 'pcie-only.xdc').write_text(''.join(xdc))
    integrate(v)
    paths = sorted(file for file in out.rglob('*') if file.is_file())
    (out / 'source.sha256').write_text(''.join(
        f'{hashlib.sha256(f.read_bytes()).hexdigest()}  {f.relative_to(out)}\n' for f in paths))
    if tag == FIXED and (out/'source.sha256').read_bytes() != (HERE/'drone3.sha256').read_bytes():
        raise ValueError('Staged Drone 3 sources differ from the reviewed manifest')
    if tag == TUNED:
        # Refuse to stamp the release profile on a locally changed probe.
        if (out/'source.sha256').read_bytes() != (HERE/'drone2.sha256').read_bytes():
            raise ValueError('Staged Drone 2 sources differ from the reviewed manifest')
    print(f'YUY8_STAGE_OK {out} {tag:#x}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('probe', type=Path, help='adapt/q128/probe from sim/build_all.sh')
    parser.add_argument('out', type=Path)
    parser.add_argument('--event-pilot', action='store_true',
                        help='Fix the independent simulator to AV1 Event and AV2 Pilot')
    args = parser.parse_args()
    stage(args.probe.resolve(strict=True), args.out.resolve(), args.event_pilot)
