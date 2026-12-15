"""Reproduce the AC measurements and bounded comparisons from verified replays."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from statistics import fmean
import struct
import subprocess
from tempfile import TemporaryDirectory

from av1_sweep import digest

REFERENCE = Path(__file__).with_name('av1-sweep.json')


def load(file):
    return json.loads(file.read_text())


def native(file, count, expected):
    """Hash the concatenation of native packets without IVF framing."""
    h = sha256()
    size = 0
    with file.open('rb') as src:
        assert src.read(32)[:4] == b'DKIF'
        for _ in range(count):
            n, _ = struct.unpack('<IQ', src.read(12))
            packet = src.read(n)
            assert len(packet) == n > 0
            h.update(packet)
            size += n
        assert size == expected and not src.read(1)
    return h.hexdigest()


def compact(record, ivf):
    assert digest(ivf) == record['ivf_sha256']
    if record['codec'] == 'AV02':
        assert record['stock_matching_frames'] == record['frames']
    return dict(native_bytes=record['native_bytes'], mbps=round(record['mbps_at_30fps'], 10),
                vmaf=round(record['mean_vmaf'], 9), p05=record['p05_vmaf'],
                keys=len(record['key_indices']), peak_bytes=record['peak_bytes'],
                native_sha256=native(ivf, record['frames'], record['native_bytes']),
                decoded_sha256=record['decoded_visible_sha256'])


def paired(folder):
    run, neg = load(folder/'results.json'), load(folder/'neg.json')
    base = run['av1']
    av1 = compact(base, folder/'AV01.ivf')
    av1['neg'] = round(neg['AV01'], 9)
    points = {}
    for row in run['points']:
        p = row['av2']
        for k in ('frames','reference_sha256','visible_sha256','color','model','vmaf_version'):
            assert p[k] == base[k]
        key = "l{limit}-d{ac_deadzone}-b{boost}".format(**p)
        points[key] = compact(p, folder/key/'stream.ivf')
        points[key]['neg'] = round(neg[key], 9)
    lo, hi = (points[k] for k in ('l25-d2-b0', 'l25-d3-b32'))
    estimate = None
    if lo['vmaf'] <= av1['vmaf'] <= hi['vmaf'] and hi['vmaf'] > lo['vmaf']:
        weight = (av1['vmaf'] - lo['vmaf'])/(hi['vmaf'] - lo['vmaf'])
        size = lo['native_bytes'] + weight*(hi['native_bytes'] - lo['native_bytes'])
        estimate = dict(av2_mbps=round(size*240e-6/base['frames'], 9),
                        change_pct=round(100*(size/av1['native_bytes']-1), 6))
    return dict(frames=base['frames'], padded_sha256=base['reference_sha256'],
                visible_sha256=base['visible_sha256'], cam6=av1, ac=points,
                at_cam6_vmaf=estimate)


def neg(ref, decoded, version):
    with TemporaryDirectory() as work:
        log = Path(work)/'neg.json'
        subprocess.run(['vmaf', '-q', '-r', ref, '-d', decoded, '-w', '1920', '-h', '1080',
                        '-p', '420', '-b', '8', '--threads', '4', '--json', '--model',
                        'version=vmaf_v0.6.1neg', '-o', log], check=True)
        output = load(log)
    assert output['version'] == version
    assert [f['frameNum'] for f in output['frames']] == list(range(12))
    return round(fmean(f['metrics']['vmaf'] for f in output['frames']), 9)


def excerpt(old, av1, short):
    control = load(av1/'report.json')
    for key in ('frames','input_sha256','visible_sha256','source_sha256'):
        assert control[key] == old[key], key
    for name, record in control['profiles'].items():
        assert record['matched_dav1d'] == 12 and record['overflows'] == 0
        if name in old['profiles']:
            assert record['ivf_sha256'] == old['profiles'][name]['ivf_sha256']
        if name == 'combined' and old['profiles'][name].get('matched_cam6_packets'):
            assert record['matched_cam6_packets'] == 12
    folder = short/'l25-d3-b32'
    p = load(folder/'quality.json')
    assert (p['limit'], p['ac_deadzone'], p['boost'], p['frames']) == (25,3,32,12)
    ref = folder/'visible.i420'
    assert digest(short/'reference.i420') == old['input_sha256'] == p['reference_sha256']
    assert digest(ref) == old['visible_sha256'] == p['visible_sha256'] == digest(av1/'reference.yuv')
    assert digest(folder/'decoded.i420') == p['decoded_visible_sha256']
    assert p['model'] == 'vmaf_v0.6.1' and p['codec'] == 'AV02'
    point = compact(p, folder/'stream.ivf')
    point['neg'] = neg(ref, folder/'decoded.i420', p['vmaf_version'])
    controls = {}
    for mode, row in control['profiles'].items():
        if mode in old['profiles']:
            continue
        path = av1/mode
        assert digest(path/'output.ivf') == row['ivf_sha256']
        assert native(path/'output.ivf', 12, row['bytes']) == row['native_sha256']
        assert digest(path/'visible.i420') == row['decoded_visible_sha256']
        assert load(path/'score.json')['version'] == p['vmaf_version']
        controls[mode] = dict(native_bytes=row['bytes'], mbps=row['mbps'], vmaf=row['mean_vmaf'],
                              neg=neg(ref,path/'visible.i420',p['vmaf_version']),
                              native_sha256=row['native_sha256'])
    estimate = None
    samples = sorted(controls.values(), key=lambda a: a['native_bytes'])
    for a,b in zip(samples,samples[1:]):
        x,y,t = a['native_bytes'],b['native_bytes'],point['native_bytes']
        if x <= t <= y and x < y:
            estimate = {}
            for metric in ('vmaf','neg'):
                q = a[metric] + (t-x)*(b[metric]-a[metric])/(y-x)
                estimate['av1_'+metric] = round(q, 6)
                estimate['delta_'+metric] = round(point[metric]-q, 6)
    return dict(padded_sha256=p['reference_sha256'], visible_sha256=p['visible_sha256'],
                ac=point, uniform_av1=controls, at_ac_rate=estimate)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('paired', type=Path)
    parser.add_argument('short', type=Path)
    parser.add_argument('controls', type=Path)
    args = parser.parse_args()
    records = load(REFERENCE)
    data = dict(fps=30, model='vmaf_v0.6.1', neg_model='vmaf_v0.6.1neg',
                cli=load(args.paired/'chart/results.json')['av1']['vmaf_version'],
                av1_sweep_sha256=digest(REFERENCE), paired={}, equal_rate_12={})
    for name, old in records.items():
        scene = 'high_gain' if name == 'dim' else name
        data['paired'][scene] = paired(args.paired/scene)
        data['equal_rate_12'][scene] = excerpt(old, args.controls/name, args.short/name)
    print(json.dumps(data, indent=2))
