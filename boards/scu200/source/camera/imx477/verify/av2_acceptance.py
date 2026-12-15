"""Check AC quality on one verified cam7 take and its adaptive AV1 replay."""
import argparse
import json
from pathlib import Path
from statistics import fmean
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'host'))
from av2_benchmark import adaptive_replay, compare, file_hash, find_vmaf, pct, require
from cam7 import TILE_AC


def read(path):
    return json.loads(path.read_text())


def scores(path, info):
    results = read(path)
    require(results['version'] == info['vmaf_version'] and
            len(results['frames']) == info['frames'], 'Changed scoring version or count')
    values = []
    for i, row in enumerate(results['frames']):
        value = float(row['metrics']['vmaf'])
        require(row['frameNum'] == i and 0 <= value <= 100, f'Invalid VMAF at {i}')
        values.append(value)
    return values


def supplement(info, ref, decoded, report, standard):
    require(file_hash(ref) == info['visible_sha256'], 'Wrong visible input')
    values = scores(standard, info)
    require(abs(fmean(values)-info['mean_vmaf']) < 1e-5 and
            pct(values, .05) == info['p05_vmaf'], 'Changed standard VMAF scores')
    info['min_vmaf'] = min(values)
    info['frames_at_or_below_90'] = sum(value <= 90 for value in values)
    digest = file_hash(decoded)
    require(digest == info['decoded_visible_sha256'], 'Wrong visible decode')
    subprocess.run([find_vmaf(), '-q', '-r', ref, '-d', decoded, '-w', '1920', '-h', '1080',
                    '-p', '420', '-b', '8', '--threads', '4', '--json', '--model',
                    'version=vmaf_v0.6.1neg', '-o', report], check=True)
    info['mean_vmaf_neg'] = fmean(scores(report, info))


def validate(folder):
    ac = read(folder/'quality.json')
    verified = read(folder/'verified.json')
    for field in ('frames', 'native_bytes', 'layout', 'reference_sha256', 'ivf_sha256',
                  'decoded_visible_sha256', 'decoder_sha256', 'supplied_image_sha256',
                  'key_indices', 'first_id', 'last_id', 'missing_ids', 'sensor_fps'):
        require(verified[field] == ac[field], f'Capture verification mismatch for {field}')
    count = ac['frames']
    require(ac['layout'] == TILE_AC and ac['missing_ids'] == 0 and
            count == verified['stock_matching_frames'] == verified['model_matching_packets'],
            'Incomplete verification of cam7 layout 3')
    require(file_hash(folder/'reference.i420') == ac['reference_sha256'] and
            file_hash(folder/'av2.ivf') == ac['ivf_sha256'], 'Capture changed after scoring')
    replay = folder/'adaptive-av1'
    av1 = adaptive_replay(replay, ac['scene'])
    profile = read(replay/'report.json')['profiles']['combined']
    av1['decoded_visible_sha256'] = profile['decoded_visible_sha256']
    comparison = compare(av1, ac)
    supplement(ac, folder/'visible.i420', folder/'decoded.i420', folder/'neg.json', folder/'scores.json')
    supplement(av1, replay/'reference.yuv', replay/'combined/visible.i420', replay/'neg.json',
               replay/'combined/score.json')
    comparison.update(mean_above_90=ac['mean_vmaf'] > 90,
                      neg_change=ac['mean_vmaf_neg']-av1['mean_vmaf_neg'],
                      lower_rate_at_equal_or_higher_quality=(
                          ac['native_bytes'] < av1['native_bytes'] and ac['mean_vmaf'] >= av1['mean_vmaf']))
    result = dict(av2=ac, av1=av1, comparison=comparison, model_matching_packets=count,
                  stock_matching_frames=count)
    (folder/'acceptance.json').write_text(json.dumps(result, indent=2)+'\n')
    print(folder.name, comparison, flush=True)
    return comparison['mean_above_90']


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('capture', type=Path)
    args = parser.parse_args()
    if not validate(args.capture):
        raise SystemExit('Mean AV2 VMAF did not exceed 90')
