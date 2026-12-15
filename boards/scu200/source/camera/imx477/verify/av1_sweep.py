"""Replay the local SU45P single-tile Q80 AV1 oracle on padded camera input."""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import sys


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def visible_input(padded, visible, count):
    # The C model recreates the padding on ingress. Reject inputs for which
    # that would silently change samples relative to the AV2 replay.
    with padded.open('rb') as src, visible.open('wb') as dst:
        for frame in range(count):
            for sub in (1, 2, 2):
                pixels = 1920*1080//(sub**2)
                pad = 1920*8//(sub**2)
                dst.write(src.read(pixels))
                if src.read(pad) != b'\x80' * pad:
                    raise ValueError(f'Invalid neutral padding in picture {frame}')


def packets(path, count):
    with path.open('rb') as f:
        header = f.read(32)
        if header[:4] != b'DKIF' or header[8:12] != b'AV01':
            raise ValueError(f'Expected AV1 IVF {path}')
        for i in range(count):
            size, _ = struct.unpack('<IQ', f.read(12))
            data = f.read(size)
            if not size or len(data) != size:
                raise ValueError(f'Invalid AV1 packet {i}')
            yield data
        if f.read(1):
            raise ValueError('Unexpected trailing packet')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('project', type=Path, help='local scu-imx477-av1 experiment tree')
    p.add_argument('input', type=Path, help='neutral-padded 1920x1088 I420')
    p.add_argument('output', type=Path, help='new results directory')
    p.add_argument('--cam6', type=Path, help='corresponding archived AV01.ivf for byte comparison')
    p.add_argument('--modes', nargs='+', default=['combined','ac48','ac56','ac64'])
    p.add_argument('--rebuild', action='store_true', help='compile a fresh oracle in the results tree')
    args = p.parse_args()
    project = args.project.resolve()
    sys.path.insert(0, str(project/'ports/su45/experiments/control'))
    import run
    # Extra uniform controls only change the C oracle's AC setting.
    # Keep the original adaptive policy and the default run list intact.
    for cutoff in range(97):
        run.PROFILES.setdefault(f'ac{cutoff}', (0, cutoff, 3000, 30))
    if any(mode not in run.PROFILES for mode in args.modes):
        p.error('Unsupported local AV1 model profile')
    out = args.output.resolve()
    count, extra = divmod(args.input.stat().st_size, 3133440)
    if count < 2 or extra:
        p.error('Input must contain at least two complete padded frames')
    if args.cam6 and 'combined' not in args.modes:
        p.error('Include combined to check hardware packets')
    out.mkdir(parents=True)
    binary = project/'build/experiments-su45/quality/combined'
    if args.rebuild:
        binary = out
        run.q.build(binary, run.inject)
    src = out/'reference.yuv'
    visible_input(args.input, src, count)
    report = dict(frames=count, input_sha256=digest(args.input), visible_sha256=digest(src),
                  source_sha256=digest(binary/'sweep.c'), oracle_sha256=digest(binary/'sweep'),
                  profiles={})
    for mode in args.modes:
        work = out/mode
        work.mkdir()
        rows, ivf_hash = run.evaluate(binary,src,mode,count,work)
        result = run.summarize(rows,mode)
        native = hashlib.sha256()
        for payload in packets(work/'output.ivf', count):
            native.update(payload)
        if mode.startswith('ac') and any(r['cutoff'] != int(mode[2:]) for r in rows):
            raise ValueError(f'Unexpected uniform AC setting in {mode}')
        result.update(ivf_sha256=ivf_hash, native_sha256=native.hexdigest(),
                      decoded_visible_sha256=digest(work/'visible.i420'),
                      peak_bytes=max(r['bytes'] for r in rows))
        if args.cam6 and mode == 'combined':
            for i,(actual,model) in enumerate(zip(packets(args.cam6,count),
                                                 packets(work/'output.ivf',count),strict=True)):
                if actual != model:
                    raise ValueError(f'AV1 model disagrees with cam6 at frame {i}')
            result['matched_cam6_packets'] = count
        report['profiles'][mode] = result
        print(mode,result,flush=True)
        (out/'report.json').write_text(json.dumps(report,indent=2)+'\n')


if __name__ == '__main__':
    main()
