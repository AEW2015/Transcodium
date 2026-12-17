#!/usr/bin/env python3
"""Recover the interrupted Rockies baseline using an overlapping verified replay.

Normal reproductions use one uninterrupted run. This utility only covers
the interrupted capture bounded by the recorded input and simulator hashes.
"""
from argparse import ArgumentParser
import csv
from hashlib import sha256
import json
from pathlib import Path
from report import load, save_table, MANIFEST
from verify import CODECS, FILE, FRAME, RAW_BYTES, PERIOD, require, score, file_hash

KEY = 'rockies-fast'
SIM = '83272c97cab733c6075fd0fc05cc5f46831c1c5fd08e8aa1c91adc5958c9f335'
OFFSET, JOIN, END, N = 70, 104, 105, 120


def timings(folder):
    with (folder/'timings.csv').open() as f:
        return [{k:int(v) for k,v in r.items()} for r in csv.DictReader(f)]


def read(path, codec, total, rows):
    with path.open('rb') as stream:
        header = FILE.pack(b'DKIF',0,FILE.size,codec.encode(),1920,1088,30,1,total,0)
        require(stream.read(FILE.size)==header, 'Bad IVF')
        result=[]
        for i,row in enumerate(rows):
            n,t = FRAME.unpack(stream.read(FRAME.size))
            packet = stream.read(n)
            require(i==t and n==len(packet)==row['av'+codec[-1]+'_packet_bytes'], 'Bad packet')
            result.append(packet)
        require(not stream.read(1), 'Unexpected data')
    return result


def recover(partial, replay, dest):
    first,tail = timings(partial), timings(replay)
    info = load(replay/'capture.json')
    require(info['simulator_sha256']==SIM and info['scene']==KEY and
            len(first)==END and len(tail)==N-OFFSET, 'Wrong replay')
    source=(partial/'reference.i420').resolve(strict=True)
    require(file_hash(source)==MANIFEST['tests'][KEY]['raw_sha256'], 'Bad reference')
    require([r['frame'] for r in first]==list(range(END)), 'Discontinuous prefix')
    for i in range(OFFSET+30,END):
        a,b = first[i],tail[i-OFFSET]
        require(all(a[k]==b[k] for k in a if k not in ('frame','first_request','last_read')),
                f'Timing or packet mismatch at {i}')
    require(first[JOIN]['av1_key'] and first[JOIN]['av2_key'], 'Join must have two keys')
    times = first[:JOIN]+[dict(row,frame=i) for i,row in enumerate(tail[JOIN-OFFSET:],JOIN)]
    hashes=[]
    with source.open('rb') as ref:
        for i in range(N):
            digest=sha256(ref.read(RAW_BYTES)).hexdigest()
            if i>=OFFSET:
                require(digest==info['rows']['AV01'][i-OFFSET]['raw_sha256'], 'Wrong tail frame')
            hashes.append(digest)
    packets={}
    for codec in CODECS:
        f=codec+'.ivf'
        a=read(partial/f,codec,N,first)
        b=read(replay/f,codec,N-OFFSET,tail)
        require(a[OFFSET+30:]==b[30:END-OFFSET], 'Last five overlapping packets must match')
        packets[codec]=a[:JOIN]+b[JOIN-OFFSET:]
    dest.mkdir(parents=True,exist_ok=False)
    (dest/'reference.i420').symlink_to(source)
    info['count']=N
    info['replay_segments']=[dict(start=0,stop=JOIN,origin=0),dict(start=JOIN,stop=N,origin=OFFSET)]
    info['overlap_match']=list(range(OFFSET+30,END))
    for codec in CODECS:
        tag='av'+codec[-1]
        rows=[]
        with (dest/(codec+'.ivf')).open('xb') as out:
            out.write(FILE.pack(b'DKIF',0,FILE.size,codec.encode(),1920,1088,30,1,N,0))
            for i,(r,body) in enumerate(zip(times,packets[codec],strict=True)):
                out.write(FRAME.pack(len(body),i))
                out.write(body)
                local=i if i<JOIN else i-OFFSET
                row=dict(sensor_id=local+1,ticks=local*PERIOD,key=bool(r[tag+'_key']),
                         first_cycles=r[tag+'_first_byte'],last_cycles=r[tag+'_last_byte'],
                         tile_bytes=r[tag+'_tile_bytes'],packet_bytes=len(body),raw_sha256=hashes[i],
                         packet_sha256=sha256(body).hexdigest(),dma_to_packet_ns=None)
                if codec=='AV02':
                    row['profile']=info['profile']
                rows.append(row)
        info['rows'][codec]=rows
    save_table(dest/'timings.csv',times)
    (dest/'capture.json').write_text(json.dumps(info,indent=2)+'\n')
    score(dest,info,times)
    print('JOIN_PASS paired packets 100..104 identical, dual key at 104, 120 independent decoder outputs per codec')


if __name__=='__main__':
    p=ArgumentParser(description=__doc__)
    for name in ('partial','replay','dest'):
        p.add_argument(name,type=Path)
    a=p.parse_args()
    recover(a.partial,a.replay,a.dest)
