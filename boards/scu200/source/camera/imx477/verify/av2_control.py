"""Three-picture stock AVM software experiment only. No access to the camera or encoder."""
import argparse
import json
from pathlib import Path
import re
import subprocess

from av2_replay import extract
from av2_benchmark import AVM, compare, file_hash, measure, require

OPTIONS = ('--disable-warning-prompt --ivf --i420 --width=1920 --height=1088 --fps=30/1 '
           '--bit-depth=8 --input-bit-depth=8 --cpu-used=9 --threads=2 --lag-in-frames=0 '
           '--passes=1 --end-usage=q --kf-max-dist=120 --max-partition-size=64 --enable-fwd-kf=0 '
           '--deltaq-mode=0 --enable-tpl-model=0 --enable-cdef=0 --enable-ccso=0 '
           '--enable-deblocking=0 --enable-restoration=0').split()


def validate(log, q):
    modes = re.findall(r'POC:\s*(\d+)\s*\[\s*(KEY|INTER)\s*\].*?\[Q:\s*(\d+)\]', log.read_text())
    require(modes == [(str(i), 'INTER' if i else 'KEY', str(q)) for i in range(3)],
            f'Unexpected AVM quantizer or frame sequence. Check {log}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('cam6', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--qp', nargs='+', type=int, default=[90, 110, 130])
    args = parser.parse_args()
    out = args.output
    out.mkdir(parents=True)
    archives, keys, count = extract([(args.cam6, 0, 3)], out, 'software-control')
    require(keys == [0], 'Use a recording beginning with one key and two inter pictures')
    encoder = AVM/'avmenc'
    digest = file_hash(encoder)
    require(digest == (AVM/'avmenc.sha256').read_text().split()[0], 'AVM encoder checksum mismatch')
    reference = out/'reference.i420'
    av1 = measure(out, reference, out/'AV01.ivf', 'AV01', count,
                  scene='software-control', source='archived cam6 bytes', keys=keys)
    report = dict(archive=archives, av1=av1, avmenc_sha256=digest, points=[])
    for q in args.qp:
        work = out/f'q{q}'
        work.mkdir()
        ivf, log = work/'control.ivf', work/'avmenc.log'
        options = [*OPTIONS, f'--qp={q}', f'--min-qp={q}', f'--max-qp={q}',
                   '--min-partition-size=32', '--limit=3']
        with log.open('x') as fd:
            subprocess.run([encoder, *options, '-o', ivf, reference],
                           check=True, stdout=fd, stderr=subprocess.STDOUT)
        validate(log, q)
        av2 = measure(work, reference, ivf, 'AV02', count,
                      scene='software-control', source='stock AVM software', keys=keys)
        report['points'].append(dict(options=options, score=av2, comparison=compare(av1, av2)))
        (out/'results.json').write_text(json.dumps(report, indent=2)+'\n')
        print(q, av2['mbps_at_30fps'], av2['mean_vmaf'], flush=True)


if __name__ == '__main__':
    main()
