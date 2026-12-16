"""Collect scored physical cam8 recordings with the image identity for each take."""
import argparse
import json
from pathlib import Path
from statistics import fmean
import subprocess

from dual_capture import CODECS, compare, file_hash, require
from av2_benchmark import find_vmaf
from cam8 import PROFILE_BURST, recorded_profile


def load(file):
    return json.loads(file.read_text())


def summarize(folder, neg=False):
    result = load(folder/'results.json')
    manifest = load(folder/'capture.json')
    profile = recorded_profile(manifest)
    require(result['source'] == 'J31 cam8 FPGA' and result['format'] == 'CPR8'
            and result['profile'] == profile
            and result['supplied_image_sha256'] == manifest['supplied_image_sha256']
            and result['supplied_image_sha256'], 'Expected a physical cam8 run with image hash')
    require(compare(result['AV01'], result['AV02'])['vmaf_change'] ==
            result['comparison']['vmaf_change'], 'Changed comparison')
    raw = file_hash(folder/'reference.i420')
    for codec in CODECS:
        row = result[codec]
        require(row['reference_sha256'] == raw and row['ivf_sha256'] == file_hash(folder/f'{codec}.ivf')
                and row['frames'] == len(manifest['rows'][codec]) == result['count']
                and not row['timing']['missing_ids'], f'Invalid {codec} input or gaps')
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
        require(verified.get('profile', None if profile == PROFILE_BURST else profile) == profile,
                'AV2 verification used a different CPR8 profile')
        require(all(verified[k] == result['AV02'][k] for k in
                    ('reference_sha256', 'ivf_sha256', 'decoded_visible_sha256')) and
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
