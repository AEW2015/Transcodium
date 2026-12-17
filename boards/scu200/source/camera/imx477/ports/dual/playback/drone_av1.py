#!/usr/bin/env python3
"""Set a keyframe luma AC deadzone in a private copy of the staged Q80 RTL."""
import argparse
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile


DETAIL_SHA = 'c107b79d4935467c5a7f0fd77d578a76391a6e7d7fb14e82dd80b270fd7574d5'


def prune(source, threshold):
    if not 0 <= threshold <= 131072:
        raise ValueError('Expected an 18-bit signed coefficient magnitude in 0..131072')
    if sha256(source).hexdigest() != DETAIL_SHA:
        raise ValueError('Expected the unmodified cam8 detail quant_lane.sv')
    before = b"(inter && !dc && magnitude < 18'(cutoff))"
    if source.count(before) != 1:
        raise ValueError('Unexpected quantizer guard')
    # Apply the cutoff before quantization so the coded levels, inverse DCT
    # and compressed anchor all see the same zeros. Keep exact ties.
    after = f"(!dc && magnitude < (inter ? 18'(cutoff) : 18'd{threshold}))"
    return source.replace(before, after.encode()) if threshold else source


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('rtl', type=Path, help='Private copy of the staged rtl directory')
    parser.add_argument('threshold', type=int, help='Drop key AC magnitudes below this value, 0 for control')
    args = parser.parse_args()
    lane = args.rtl / 'quant_lane.sv'
    data = prune(lane.read_bytes(), args.threshold)
    if args.threshold:
        # Replace the private directory entry even if the staged file is a hard link.
        with NamedTemporaryFile(dir=args.rtl, delete=False) as out:
            out.write(data)
        tmp = Path(out.name)
        tmp.chmod(lane.stat().st_mode & 0o777)
        tmp.replace(lane)
    print(f'AV1_KEY_AC={args.threshold} sha256={sha256(data).hexdigest()}')


if __name__ == '__main__':
    main()
