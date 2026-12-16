"""Collect scored physical cam8 recordings with the image identity for each take."""
import argparse
import json
from pathlib import Path
from statistics import fmean
import subprocess

from dual_capture import CODECS, check_av2_headers, compare, file_hash, require
from av2_benchmark import find_vmaf, timing
from av_bitrate import inputs, sizes, statistics
from cam8 import BURST_PROFILES, recorded_profile
from motion_compare import summarize as check_scores


def load(file):
    return json.loads(file.read_text())


def summarize(folder, neg=False):
    result = load(folder/'results.json')
    manifest = load(folder/'capture.json')
    profile = recorded_profile(manifest)
    require(result['source'] == 'J31 cam8 FPGA' and result['format'] == 'CPR8'
            and result['profile'] == profile and result['supplied_image_sha256']
            and all(result[k] == manifest[k] for k in
                    ('source','format','scene','clock_hz','color','count','supplied_image_sha256')),
            'Expected matching physical cam8 capture and scores')
    comparison = compare(result['AV01'], result['AV02'])
    rows = manifest['rows']
    check_av2_headers(folder, profile, rows['AV02'])
    for a,b in zip(rows['AV01'], rows['AV02'], strict=True):
        require(all(a[k] == b[k] for k in ('sensor_id','ticks','raw_sha256')), 'Unpaired capture')
    raw = inputs(folder/'reference.i420', result['count'], rows['AV02'], (result['AV01'], result['AV02']))
    windows = {}
    for codec in CODECS:
        row = result[codec]
        require(row['frames'] == len(rows[codec]) == result['count']
                and all(row[k] == result[k] for k in ('scene','source','color'))
                and row['timing'] == timing(rows[codec]), f'Invalid {codec} metadata or timing')
        lengths, keys = sizes(folder/f'{codec}.ivf', row, rows[codec])
        checked, _ = check_scores(row, folder/codec/'scores.json', lengths, sorted(keys))
        require(all(checked[k] == row[k] for k in ('worst_index','min_vmaf','frames_above_90')),
                f'Changed {codec} quality metrics')
        if len(lengths) >= 30 and len(keys) < len(lengths):
            stats, windows[codec] = statistics((lengths, keys))
            require(stats == row['variation'], f'Changed {codec} bitrate metrics')
        if neg:
            directory = folder/codec
            ref, dec = directory/'visible.i420', directory/'decoded.i420'
            require(file_hash(ref) == row['visible_sha256'] and
                    file_hash(dec) == row['decoded_visible_sha256'], 'Changed VMAF input')
            log = directory/'neg.json'
            subprocess.run([find_vmaf(), '-q', '-r', ref, '-d', dec, '-w', '1920', '-h', '1080',
                            '-p', '420', '-b', '8', '--threads', '4', '--json', '--model',
                            'version=vmaf_v0.6.1neg', '-o', log], check=True)
            output = load(log)
            require(output['version'] == row['vmaf_version'] and
                    [f['frameNum'] for f in output['frames']] == list(range(row['frames'])),
                    'Invalid NEG score output')
            row['mean_vmaf_v0_6_1neg'] = fmean(f['metrics']['vmaf'] for f in output['frames'])
    if len(windows) == 2:
        pairs = zip(windows['AV01'], windows['AV02'], strict=True)
        comparison.update(windows=len(windows['AV01']), av2_smaller_windows=sum(b<a for a,b in pairs))
    require(result['comparison'] == comparison, 'Changed comparison')
    oracle = folder/'av1-check/report.json'
    if oracle.is_file():
        report = load(oracle)
        av1 = report['profiles']['combined']
        require(report['input_sha256'] == raw and
                av1['matched_cam6_packets'] == result['count'] and
                av1['decoded_visible_sha256'] == result['AV01']['decoded_visible_sha256'],
                'AV1 model or stock decode mismatch')
        result['AV01']['matched_model_packets'] = result['count']
    if (folder/'verified.json').is_file():
        verified = load(folder/'verified.json')
        # Older layout 3/4 verifications included the shared AC layout only.
        require(verified.get('profile', None if profile in BURST_PROFILES else profile) == profile,
                'AV2 verification used a different CPR8 profile')
        require(verified['supplied_image_sha256'] == result['supplied_image_sha256'] and
                all(verified[k] == result['AV02'][k] for k in
                    ('reference_sha256', 'ivf_sha256', 'decoded_visible_sha256', 'decoder_sha256',
                     'key_indices', 'native_bytes', 'frames')) and
                verified['model_matching_packets'] == verified['stock_matching_frames'] == result['count'],
                'AV2 model or stock decode mismatch')
        result['AV02']['matched_model_packets'] = result['count']
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('output', type=Path)
    p.add_argument('captures', nargs='+', type=Path)
    p.add_argument('--neg', action='store_true', help='Also score both streams with VMAF NEG')
    args = p.parse_args()
    takes = []
    for path in args.captures:
        result = summarize(path, args.neg)
        takes.append(result)
        print(result['scene'], result['count'], *(result[k].get('mean_vmaf_v0_6_1neg', '') for k in CODECS),
              flush=True)
    args.output.write_text(json.dumps(takes, indent=2)+'\n')


if __name__ == '__main__':
    main()
