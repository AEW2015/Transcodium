"""Check the compact offline results after the generated video is removed.

This validates saved counts, hashes, timing and metric summaries. Replaying the
AV1 decoder checks requires regenerating the short native-encoder trials.
"""
from pathlib import Path
import csv
import hashlib
import json
import math
from statistics import mean

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
def read(path):return json.loads(path.read_text())
def digest(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def rows(path):
    with path.open() as source:return list(csv.DictReader(source))

def main():
    meta=read(HERE/'summary.json')
    assert meta['status']=='PASS' and not meta['missing']
    for group in ('sources','replay_scripts'):
        for name,expected in meta[group].items():
            assert digest(HERE/name)==expected,name
    pictures=rows(HERE/'frames.csv')
    grouped=rows(HERE/'scenes.csv')
    assert len(grouped)==32 and len(pictures)==1080
    outcomes={}
    for name in ('H9/90','Terra'):
        entries=[v for v in pictures if v['policy']==name]
        counts=[];max_window=0
        for j in range(1,17):
            sid=f'{j:02}'
            expected=60 if j<=2 else 30
            clip=[v for v in entries if v['scene']==sid]
            assert len(clip)==expected
            values=[v for v in grouped if v['policy']==name and v['scene']==sid]
            assert len(values)==1
            by_scene=values[0]
            assert int(by_scene['pictures'])==expected
            saved=meta['receipts'][sid][name]
            folder=ROOT/saved['folder']
            receipt=folder/('results.json' if folder.is_relative_to(HERE) else 'encode.json')
            if folder.is_relative_to(HERE):
                assert digest(receipt)==saved['receipt_sha256']
                assert digest(folder/'stream.csv')==saved['trace_sha256']
                assert read(receipt)['obu_sha256']==saved['obu_sha256']
            sizes=[]
            for k,v in enumerate(clip):
                assert int(v['frame'])==k
                size=int(v['bytes'])
                assert 0<size<=3333
                sizes.append(size)
                if k>=29:
                    window=sum(sizes[-30:])
                    assert window==int(v['window_bytes'])<=100000
                    max_window=max(max_window,window)
                    counts.append(window)
                else:assert not v['window_bytes']
                assert int(v['written'])==int(v['verified'])==15232
                assert int(v['prior'])==(0 if int(v['key']) else 15232)
                assert int(v['axi_bytes'])==32*(int(v['prior'])+30464)
                assert int(v['ref_pcie_bytes'])==0 and float(v['arrival_delay_ms'])<=50
            assert int(by_scene['peak_frame_bytes'])==max(sizes)
            assert math.isclose(float(by_scene['bps']),sum(sizes)*240/expected)
        for group,keep in (('flight',lambda r:int(r['scene'])<=2),('first_30',lambda r:int(r['frame'])<30)):
            subset=[v for v in entries if keep(v)]
            saved=meta[group][name]
            assert len(subset)==saved['pictures']
            assert saved['over_cap']==saved['late']==0
            for field in ('vmaf','ssim'):
                assert math.isclose(mean(float(v[field]) for v in subset),saved[field])
        assert len(counts)==76
        outcomes[name]=dict(clips=16,pictures=len(entries),rolling_windows=len(counts),
            peak_rolling_bytes=max_window,peak_packet_bytes=max(int(v['bytes']) for v in entries))
    print(json.dumps(dict(status='PASS',scope='Retained metrics and receipts',policies=outcomes),indent=2))

if __name__=='__main__':
    if not __debug__:raise RuntimeError('Run without -O')
    main()
