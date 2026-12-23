"""Check completed receipt digests and rate constraints without decoding."""
from pathlib import Path
import hashlib,json,csv
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
def sha(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def check(files,root):
    for k,v in files.items():
        assert sha(root/k)==v,k
if __name__=='__main__':
    if not __debug__:raise RuntimeError('assertions required')
    r=json.loads((HERE/'receipt.json').read_text())
    assert r['status']=='PASS' and len(r['cases'])==32
    check(r['files'],HERE)
    check(r['csv'],HERE)
    check(r['dependencies'],ROOT)
    check(r['mapped'],ROOT/'F/build/map/inputs')
    for item in r['cases']:check(item['files'],HERE)
    with (HERE/'frames.csv').open() as f:all_frames=list(csv.DictReader(f))
    assert len(all_frames)==2880
    for item in r['cases']:
        rows=[q for q in all_frames if all(q[k]==item[k] for k in ('scene','variant'))]
        assert len(rows)==90 and [int(q['frame']) for q in rows]==list(range(90))
        sizes=[int(q['bytes']) for q in rows]
        assert max(sizes)<=3333
        for i in range(29,90):
            assert int(rows[i]['window_bytes'])==sum(sizes[i-29:i+1])<=100000
    print('PASS 32 traces, 2,880 packets, 1,952 overlapping one-second windows')
