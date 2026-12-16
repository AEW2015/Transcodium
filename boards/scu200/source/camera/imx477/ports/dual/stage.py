#!/usr/bin/env python3
"""Compose the unchanged adaptive AV1 and AC AV2 cores on one SCU200."""
import argparse
from pathlib import Path
from runpy import run_path
import shutil
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent


def stage(out, *, motion=False, burst=False, detail=False, adaptive=False):
    av2 = run_path(str(HERE.parent / 'av2/stage.py'))
    av2['stage']('scu200', out, motion=motion, burst=burst, detail=detail, adaptive=adaptive)
    with TemporaryDirectory(dir=out) as scratch:
        core = Path(scratch) / 'av1'
        run_path(str(HERE.parent / 'su45/stage.py'))['stage'](core)
        for folder in ('rtl', 'host'):
            for file in (core / folder).iterdir():
                dest = out / folder / file.name
                if dest.exists():
                    raise ValueError(f'Duplicate source {dest}')
                shutil.copyfile(file, dest)
    platform = out / 'platform'
    # The identical timed sensor cut to bars reaches 21,118 pending
    # words behind AV1. Preserve both streams across that burst.
    av2['replace_once'](platform/'imx477_av1_request.sv',
                        'FIFO_WRITE_DEPTH(1024)', 'FIFO_WRITE_DEPTH(32768)')
    for name in ('stream_platform.sv', 'pcie_queued_codec_transport.sv'):
        path = platform / name
        av2['replace_once'](path, "32'h376d6163", "32'h386d6163")
        path.write_text(path.read_text().replace('CAM7_REQUEST', 'CAM8_REQUEST'))
    shutil.copyfile(HERE / 'stream_pair.sv', platform / 'stream_pair.sv')
    if motion or burst or detail or adaptive:
        pair = platform / 'stream_pair.sv'
        av2['replace_once'](pair, "av2_stream #(.AC(1'b1)) encoder (",
                            av2['encoder'](motion, burst, detail, adaptive))
        footer = ("32'h80380750" if adaptive else "32'h80380650" if detail else
                  "32'h80380550" if burst else "32'h80380450")
        av2['replace_once'](pair, "32'h80380350", footer)
    (out / 'dual.txt').write_text('cam8\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('target', choices=['scu200'])
    parser.add_argument('out', type=Path)
    parser.add_argument('--adaptive', action='store_true')
    parser.add_argument('--detail', action='store_true')
    parser.add_argument('--burst', action='store_true')
    parser.add_argument('--motion', action='store_true')
    args = parser.parse_args()
    stage(args.out.resolve(), motion=args.motion, burst=args.burst, detail=args.detail, adaptive=args.adaptive)
