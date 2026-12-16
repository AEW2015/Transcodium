"""Create a verified model reference for motion-profile RTL replay."""
import argparse
from pathlib import Path

from av2_quality_replay import RAW_BYTES, point


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('reference', type=Path, help='1920x1088 padded planar I420')
    parser.add_argument('output', type=Path, help='New work directory')
    parser.add_argument('--scene', required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--legacy', action='store_true', help='Encode the earlier Q80 profile')
    mode.add_argument('--burst', action='store_true', help='Merge skipped 64x64 blocks and use rolling tile costs')
    mode.add_argument('--detail', action='store_true', help='Use the detail profile with motion and burst enabled')
    mode.add_argument('--adaptive', action='store_true', help='Detail reconstruction with adaptive tile probabilities')
    args = parser.parse_args()
    if args.adaptive:
        args.detail = True
    source = args.reference.resolve(strict=True)
    count, extra = divmod(source.stat().st_size, RAW_BYTES)
    if not count or extra:
        parser.error('Incomplete I420 input')
    args.output.mkdir(parents=True)
    (args.output/'reference.i420').symlink_to(source)
    point(args.output, args.scene, count, (25, 3, 32), motion=not args.legacy,
          burst=args.burst or args.detail, detail=args.detail, adaptive=args.adaptive)


if __name__ == '__main__':
    main()
