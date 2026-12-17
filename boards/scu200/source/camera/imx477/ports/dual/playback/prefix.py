#!/usr/bin/env python3
"""Re-score the first 30 full RTL packets with the same end-of-sequence boundary as the drone tests."""
from argparse import ArgumentParser
import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from report import ORDER, load, save_table
from verify import CODECS, FILE, FRAME, RAW_BYTES, score, require
from av2_benchmark import packets


def rescore(src, dest, n=30):
    report = load(src/'capture.json')
    total = report['count']
    require(total==120 and 'variant' not in report, 'Use the 120-picture detail baseline')
    dest.mkdir(parents=True,exist_ok=False)
    with (src/'timings.csv').open() as f:
        times=[{k:int(v) for k,v in row.items()} for row in csv.DictReader(f)][:n]
    save_table(dest/'timings.csv',times)
    report['count']=n
    for codec in CODECS:
        report['rows'][codec]=report['rows'][codec][:n]
        data=list(packets(src/f'{codec}.ivf',codec,total))
        with (dest/f'{codec}.ivf').open('xb') as stream:
            stream.write(FILE.pack(b'DKIF',0,FILE.size,codec.encode(),1920,1088,30,1,n,0))
            for i,body in enumerate(data[:n]):
                stream.write(FRAME.pack(len(body),i))
                stream.write(body)
    (dest/'capture.json').write_text(json.dumps(report,indent=2)+'\n')
    # Only this exact prefix is visible to the independent scorer.
    with TemporaryDirectory() as tmp:
        raw=Path(tmp)/'reference.i420'
        with (src/'reference.i420').open('rb') as s:
            raw.write_bytes(s.read(n*RAW_BYTES))
        ref=dest/'reference.i420'
        ref.symlink_to(raw)
        try:
            score(dest,report,times)
        finally:
            ref.unlink()


if __name__=='__main__':
    p=ArgumentParser(description=__doc__)
    p.add_argument('source',type=Path)
    p.add_argument('destination',type=Path)
    p.add_argument('scenes',nargs='*')
    args=p.parse_args()
    for k in args.scenes or ORDER:
        require(k in ORDER,'Unknown scene')
        rescore(args.source/k,args.destination/k)
