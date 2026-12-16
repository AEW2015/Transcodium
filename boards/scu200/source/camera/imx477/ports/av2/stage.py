#!/usr/bin/env python3
"""Assemble the common AV2 RTL with standalone pins or the cam7 diagnostic."""
import argparse
from pathlib import Path
from runpy import run_path
import shutil
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
CAMERA = HERE.parents[1]
SOURCE = CAMERA.parents[1]
RTL = SOURCE.parents[2] / 'codecs/av2/rtl'
SU45 = HERE.parent / 'su45'
PAIRED = SU45 / 'paired'
STREAM = HERE.parent / 'su65/stream/camera'
ADAPTIVE_RTL = {'av2_adaptive.sv', 'av2_adaptive_tables.sv'}


def replace_once(path, old, new):
    data = path.read_text()
    if data.count(old) != 1:
        raise ValueError(f'Expected exactly one {old!r} in {path}')
    path.write_text(data.replace(old, new))


def copy(src, dst, *names):
    for name in names:
        target = dst / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src / name, target)


def diagnostic(out):
    platform = out / 'platform'
    platform.mkdir()
    # Reuse the established two-slot requester, posted-write fence and CDC.
    # prepare.transport() is independent of the old Q80 asset flow.
    transport = run_path(str(PAIRED / 'prepare.py'))['transport']
    with TemporaryDirectory(dir=out) as scratch:
        transport(Path(scratch), platform)
    mover = platform / 'pcie_queued_codec_transport.sv'
    replace_once(mover, "32'h366d6163", "32'h376d6163")
    command = mover.read_text()
    if 'CAM6_REQUEST' not in command:
        raise ValueError('Missing command constant')
    mover.write_text(command.replace('CAM6_REQUEST', 'CAM7_REQUEST'))
    copy(SOURCE/'vivado', platform, 'codec_clock_bridge.xdc')
    copy(SOURCE/'rtl/common', platform, 'queued_codec_bar.sv', 'queued_codec_cq_cc.sv')
    copy(PAIRED, platform, 'stream_platform.sv', 'stream_clocks.sv', 'pcie.xdc',
         'imx477_av1_frontend.sv')
    replace_once(platform/'stream_platform.sv', "32'h366d6163", "32'h376d6163")
    copy(HERE, platform, 'stream_pair.sv')
    copy(CAMERA/'rtl', platform, 'imx477_av1_request.sv')
    replace_once(platform/'imx477_av1_request.sv', 'FIFO_WRITE_DEPTH(4096)',
                 'FIFO_WRITE_DEPTH(1024)')
    copy(STREAM, out/'camera', 'add_stream.tcl')
    copy(CAMERA, out/'camera', 'camera-io.xdc')
    copy(PAIRED, out/'camera', 'camera-ip.tcl')
    copy(PAIRED, out, 'ip.tcl', 'route.tcl')


def encoder(motion, burst, detail=False, adaptive=False):
    detail = detail or adaptive
    params = ".AC(1'b1)"
    if motion or burst or detail:
        params += ",.MOTION(1'b1)"
    if burst or detail:
        params += ",.BURST(1'b1)"
    if detail:
        params += ",.DETAIL(1'b1)"
    if adaptive:
        params += ",.ADAPTIVE(1'b1)"
    return f"av2_stream #({params}) encoder ("


def stage(target, out, *, motion=False, burst=False, detail=False, adaptive=False):
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        raise ValueError('Expected a new or empty stage directory')
    sources = {p.name for p in RTL.glob('*.sv')}
    if adaptive:
        if not ADAPTIVE_RTL <= sources:
            raise ValueError(f'Missing adaptive sources {sorted(ADAPTIVE_RTL-sources)}')
    else:
        sources -= ADAPTIVE_RTL
    if not {'av2_stream.sv', 'av2_range.sv', 'av2_means.sv', 'av2_predict.sv',
            'av2_syntax.sv'} <= sources:
        raise ValueError(f'Incomplete encoder source list {sorted(sources)}')
    copy(RTL, out/'rtl', *sorted(sources))
    copy(CAMERA/'host', out/'host', 'av2_packet.py')
    cam = out/'camera/rtl'
    copy(CAMERA/'rtl', cam, 'imx477_av1_source.sv', 'imx477_compact_demosaic.sv')
    copy(STREAM, cam, 'imx477_stream_camera.sv')
    copy(SU45/'camera/rtl', cam, 'imx477_video.v', 'imx477_pattern.sv',
         'rgb_yuyv.sv', 'imx477_stream_ingress.sv', 'imx477_av1_stream.sv')
    replace_once(cam/'imx477_av1_stream.sv', 'su65_av1_stream encoder (',
                 encoder(motion, burst, detail, adaptive))
    # The pin stream has no CPR8 footer. Keep its detail marker and record
    # the packetizer flags separately. Only cam8 advertises layout 7.
    if adaptive and target == 'su45':
        (out/'adaptive.txt').write_text('packet(tile, index, ac=True, motion=True, adaptive=True)\n')
        (out/'detail.txt').write_text('profile=80380650\n')
    elif adaptive:
        (out/'adaptive.txt').write_text('profile=80380750\n')
    elif detail:
        (out/'detail.txt').write_text('profile=80380650\n')
    elif burst:
        (out/'burst.txt').write_text('profile=80380550\n')
    if motion or burst or detail or adaptive:
        (out/'motion.txt').write_text('inter_qindex=128\n')
    if target == 'scu200':
        diagnostic(out)
    elif target == 'su45':
        copy(SU45, out, 'camera/add_stream.tcl', 'camera/camera-ip.tcl',
             'camera.xdc', 'camera_top.sv', 'ip.tcl', 'route.tcl')
    else:
        raise ValueError(target)
    (out/'target.txt').write_text(target+'\n')
    # Compile the same scripts as AV1. Also check the generated 187.5 MHz
    # clock in the implemented design rather than trusting an RTL parameter.
    replace_once(out/'route.tcl', 'open_run impl_1\n', '''open_run impl_1
set av2_clocks [get_clocks -quiet -filter {PERIOD >= 5.332 && PERIOD <= 5.335}]
if {![llength $av2_clocks]} {error "Missing AV2 187.5 MHz clock"}
puts "AV2_CODEC_CLOCK $av2_clocks"
''')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('target', choices=['su45', 'scu200'])
    parser.add_argument('out', type=Path)
    parser.add_argument('--adaptive', action='store_true', help='Detail with within-tile CDF updates')
    parser.add_argument('--detail', action='store_true')
    parser.add_argument('--burst', action='store_true')
    parser.add_argument('--motion', action='store_true')
    args = parser.parse_args()
    if (args.motion or args.burst or args.detail or args.adaptive) and args.target != 'su45':
        parser.error('Use ports/dual for motion and later profiles on SCU200')
    stage(args.target, args.out.resolve(), motion=args.motion, burst=args.burst,
          detail=args.detail, adaptive=args.adaptive)
