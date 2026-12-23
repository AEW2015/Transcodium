"""Whole-picture erasure and independent restart using physical 480p sender packets."""
import sys, csv, json, hashlib, argparse
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from D.bench.extended_loss import decode_pair
from inspect_av1 import units
from hashlib import sha256

def check(folder):
    raw=(folder/'stream.obu').read_bytes()
    rows=list(csv.DictReader((folder/'stream.csv').open()))
    keys=[j for j,row in enumerate(rows) if int(row['key'])]
    assert keys==[0,11,14]
    packets=[]
    p=0
    for row in rows:
        size=int(row['bytes'])
        packet=raw[p:p+size]
        units(packet,bool(int(row['key'])))
        packets.append(packet)
        p+=size
    assert p==len(raw) and len(rows)==30
    full,digest=decode_pair(raw,len(rows))
    # Independent resets omit pictures which depend on erased reference pictures.
    proofs=[]
    for lost,target in [([9],11),([9,11],14)]:
        prior=decode_pair(b''.join(packets[:9]),9)[0]
        suffix,restart=decode_pair(b''.join(packets[target:]),len(full)-target)
        assert full[:9]==prior and full[target:]==suffix
        displayed=prior+[prior[-1]]*(target-9)+suffix
        assert len(displayed)==30
        proofs.append(dict(missing=lost,restart=target,held=target-9,ms=(target-9)*1000/30,
          different=sum(x!=y for x,y in zip(full,displayed)),suffix_frames=len(suffix),
          suffix_sha256=restart,exact=True))
    return dict(scene=folder.name,keys=keys,obu_sha256=sha256(raw).hexdigest(),full_sha256=digest,tests=proofs)
if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('arch',choices='EFGH')
    a=ap.parse_args().arch
    docs=[check(f) for f in sorted((ROOT/'evidence'/('board'+a+'-repair')/(a+'-480p30')).glob('[0-9][0-9]'))]
    assert len(docs)==16
    (ROOT/a/'results/recovery.json').write_text(json.dumps(docs,indent=1)+'\n')
    print('PASS',a,len(docs),'clips × 2 loss schedules × 2 decoders')
