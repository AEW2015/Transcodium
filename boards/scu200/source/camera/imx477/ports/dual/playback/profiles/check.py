"""Validate traces for all control and switched simulations, including commits on inter pictures."""
import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path
import re
from statistics import fmean

def check(value, message):
    if not value:
        raise ValueError(message)

def read(path):
    return json.loads(path.read_text())

def write(path, rows):
    with path.open("w", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=rows[0].keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)

def main(root, town):
    prefix = 'town' if town else 'test'
    scenes = ('town',) if town else ('town', 'rockies-fast', 'rockies-slow', 'coast-slow')
    n = 30 if town else 6
    mixed = 'PPPPPEEEEE'*3 if town else 'PEPEPE'
    simulator = sha256((root/'sim').read_bytes()).hexdigest()
    all_frames, summaries = [], []
    switches = inter_commits = 0
    for name in scenes:
        reference = None
        for mode in ('P','E',mixed):
            path = root/f'{prefix}-{mode}'/'candidate'
            folder = path/name
            cap = read(folder/'capture.json')
            scores = read(folder/'results.json')
            log = (path/(name+'.log')).read_text()
            applied = re.findall(r'^profile frame=(\d+) mode=([PE]) first_word=(\d+)$',log,re.M)
            expected = mode if len(mode)==n else mode*n
            check('PLAYBACK_PASS' in log and len(applied)==n and cap['count']==n, log[-220:])
            check(cap['simulator_sha256']==simulator==scores['simulator_sha256'], 'Wrong simulator')
            with (folder/'timings.csv').open() as f:
                timings = list(csv.DictReader(f))
            check(len(timings)==n, 'Short timing log')
            for i,(frame,m,word) in enumerate(applied):
                check(int(frame)==i and m==expected[i], 'Mode does not match request')
                t = timings[i]
                check(int(t['first_planar'])==int(word) and
                      int(word)+int(t['pair_done'])<6250000, 'Bad mode edge or deadline')
                if i and expected[i]!=expected[i-1]:
                    switches += 1
                    inter_commits += int(not cap['rows']['AV02'][i]['key'])
            for tag in ('AV01','AV02'):
                rows = cap['rows'][tag]
                raw = [r['raw_sha256'] for r in rows]
                if reference is None:
                    reference = raw
                check(raw==reference and len(raw)==n, 'Different input')
                check(scores[tag]['ivf_sha256']==sha256((folder/(tag+'.ivf')).read_bytes()).hexdigest(),
                      'Stream digest mismatch')
                v = [x['metrics']['vmaf'] for x in read(folder/tag/'scores.json')['frames']]
                check(len(v)==n and abs(fmean(v)-scores[tag]['mean_vmaf'])<1e-5, 'Score mismatch')
                for i, (r,t) in enumerate(zip(rows,timings)):
                    all_frames.append(dict(scene=name, schedule=mode, frame=i, active=expected[i], codec=tag,
                        key=int(r['key']), packet_bytes=r['packet_bytes'], vmaf_v0=v[i],
                        last_ms=round((r['last_cycles']+int(t['first_planar']))/187500,6),
                        pair_ms=round((int(t['first_planar'])+int(t['pair_done']))/187500,6),
                        packet_sha256=r['packet_sha256']))
                sub = all_frames[-n:]
                summaries.append(dict(scene=name, schedule=mode, codec=tag, frames=n,
                    keys=sum(x['key'] for x in sub),
                    mbps=round(fmean(x['packet_bytes'] for x in sub)*240e-6,6),
                    peak_bytes=max(x['packet_bytes'] for x in sub), vmaf_v0=round(fmean(v),6),
                    max_last_ms=max(x['last_ms'] for x in sub), max_pair_ms=max(x['pair_ms'] for x in sub)))
        for tag in ('AV01','AV02'):
            chosen = [r for r in all_frames if r['scene']==name and r['codec']==tag]
            # Each first packet is a fresh key. Later frames may depend on a different history.
            check(chosen[0]['packet_sha256']==chosen[2*n]['packet_sha256'] and
                  chosen[0]['packet_sha256']!=chosen[n]['packet_sha256'], 'First-frame control failed')
    check(inter_commits>0 and switches>1,'No transitions on inter frames')
    write(root/f'{prefix}-frames.csv', all_frames)
    write(root/f'{prefix}-summary.csv', summaries)
    print(f'PROFILES_PASS {len(all_frames)//2} pairs, {switches} changes, {inter_commits} on AV2 inters')

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('build',type=Path)
    parser.add_argument('--town',action='store_true')
    args=parser.parse_args()
    main(args.build,args.town)
