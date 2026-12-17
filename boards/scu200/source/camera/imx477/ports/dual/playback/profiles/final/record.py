"""Verify applied modes and record one row per paired frame.

A control must use the same codec's full schedule from a fresh reset. Cross-
codec timing may differ. Encoded bytes, references and decoded pixels must match.
"""
import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path
import re
from statistics import fmean

HERE = Path(__file__).resolve().parent
NAMES = {"P": "Pilot", "E": "Event"}
CODES = {name: code for code, name in NAMES.items()}
LOG = re.compile(r"^profile frame=(\d+) requested=([PE]{2}) applied=([PE]{2}) first_word=(\d+)$", re.M)


def load(path):
    return json.loads(path.read_text())


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def verify(build, controls, run, scene, modes, count, control_prefix):
    folder = build/run/'candidate'/scene
    cap = load(folder/'capture.json')
    info = load(folder/'results.json')
    log = folder.with_suffix('.log').read_text()
    trace = LOG.findall(log)
    with (folder/'timings.csv').open() as stream:
        timings = list(csv.DictReader(stream))
    require(cap['source']=='cam8 Verilator playback simulation' and cap['scene']==scene
            and cap['variant']['profile_select']=='independent_av1_av2'
            and cap['simulator_sha256']==info['simulator_sha256']==digest(build/'sim'),
            'Unexpected build or source')
    require(len(trace)==count==len(timings)==cap['count'] and 'PLAYBACK_PASS' in log,
            f'Incomplete mode or timing log in {folder}')
    hz = cap['clock_hz']
    require(hz==187500000, 'Wrong clock')
    start = load(HERE.parents[1]/'clips.json')['tests'][scene]['start']
    schedules = [s*count if len(s)==1 else s for s in modes]
    frames = []
    for i, ((index, requested, applied, first), clock) in enumerate(zip(trace, timings, strict=True)):
        target = ''.join(schedule[i] for schedule in schedules)
        finish = int(first)+int(clock['pair_done'])
        require(i==int(index)==int(clock['frame']) and requested==applied==target
                and int(first)==int(clock['first_planar']) and finish<int(clock['period'])==hz//30,
                f'Profile or deadline mismatch on pair {i+1}')
        frames.append(dict(frame=i+1, source_index=start+i, pts_ms=round(i*1000/30,6),
                           av1_profile=NAMES[applied[0]], av2_profile=NAMES[applied[1]],
                           av1_requested=NAMES[requested[0]], av2_requested=NAMES[requested[1]],
                           first_word_cycle=int(first), pair_done_ms=round(finish*1000/hz,6)))
    summary = dict(scene=scene, pairs=count, simulator_sha256=cap['simulator_sha256'],
                   max_pair_ms=max(row['pair_done_ms'] for row in frames))
    for lane,tag in enumerate(('AV01','AV02')):
        name = 'av'+tag[-1]
        control = controls/(control_prefix+'-'+modes[lane])/'candidate'/scene
        base = load(control/'capture.json')
        stats, original = info[tag], load(control/'results.json')[tag]
        result = folder/(tag+'.ivf')
        require(digest(result)==stats['ivf_sha256']==original['ivf_sha256']==digest(control/result.name),
                f'{tag} output differs from control')
        for field in ('frames','visible_sha256','reference_sha256','decoder_sha256',
                      'decoded_visible_sha256','model','vmaf_version','key_indices'):
            require(stats[field]==original[field], f'{tag} {field} differs from control')
        require(stats['frames']==count and stats['model']=='vmaf_v0.6.1', 'Unexpected score format')
        scores = load(folder/tag/'scores.json')['frames']
        require(scores==load(control/tag/'scores.json')['frames'], 'Score trace changed')
        for i,(src,ref,sample,clock,row) in enumerate(zip(
                cap['rows'][tag],base['rows'][tag],scores,timings,frames,strict=True)):
            require(sample['frameNum']==i and all(src[k]==ref[k] for k in
                    ('sensor_id','ticks','raw_sha256','packet_sha256','packet_bytes','key')),
                    f'{tag} frame {i+1} differs from control')
            require(src['sensor_id']==i+1 and src['ticks']==i*hz//30
                    and src['raw_sha256']==row.setdefault('source_sha256',src['raw_sha256'])
                    and src['packet_bytes']==int(clock[name+'_packet_bytes'])
                    and int(src['key'])==int(clock[name+'_key']), 'Misaligned stream')
            row[name+'_type']='key' if src['key'] else 'inter'
            row[name+'_bytes']=src['packet_bytes']
            row[name+'_vmaf_v0']=sample['metrics']['vmaf']
            row[name+'_last_ms']=round((row['first_word_cycle']+src['last_cycles'])*1000/hz,6)
            row[name+'_packet_sha256']=src['packet_sha256']
        summary[tag] = dict(schedule=modes[lane],matched_packets=count,
            keyframes=len(stats['key_indices']),mbps=round(sum(r[name+'_bytes'] for r in frames)*240e-6/count,6),
            vmaf_v0=round(fmean(r[name+'_vmaf_v0'] for r in frames),6),
            ivf_sha256=stats['ivf_sha256'],decoded_visible_sha256=stats['decoded_visible_sha256'])
    with (folder/'frames.csv').open('w', newline='') as file:
        writer = csv.DictWriter(file,fieldnames=frames[0].keys(),lineterminator='\n')
        writer.writeheader()
        writer.writerows(frames)
    (folder/'verification.json').write_text(json.dumps(summary,indent=2)+'\n')
    print(f"{run} passed for {count} pairs, {2*count} matching packets, worst completion {summary['max_pair_ms']} ms")


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('build',type=Path)
    parser.add_argument('controls',type=Path,help='Common-mode profile simulator with town-P, town-E and test-* results')
    parser.add_argument('--regression',action='store_true',help='Verify the three short crossed-mode runs instead')
    args=parser.parse_args()
    if args.regression:
        for one,two in [('P','E'),('PEPEPE','P'),('E','PEPEPE')]:
            verify(args.build,args.controls,f'check-{one}-{two}','coast-slow',(one,two),6,'test')
    else:
        spec=load(HERE/'assignment.json')
        require(spec['fps']==30 and spec['frames']==30 and spec['source']=='town','Need the 30-frame town example')
        selection=tuple(CODES[spec[k]['profile']] for k in ('AV01','AV02'))
        verify(args.build,args.controls,'example',spec['source'],selection,spec['frames'],'town')
