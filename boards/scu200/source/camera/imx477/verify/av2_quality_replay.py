"""Replay AC model operating points and archive AV1 on exactly the same cam6 inputs."""
import argparse
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256
import json
from multiprocessing import get_context
from pathlib import Path
from statistics import fmean
import subprocess

from av2_replay import compare, extract, measure, require, RAW_BYTES, VISIBLE_BYTES, write_ivf
from ac_encoder import ACEncoder
from score_fpga_av1 import file_hash, find_vmaf


def point(out, scene, count, setting, *, motion=False, burst=False, detail=False, adaptive=False):
    limit, deadzone, boost = setting
    params = dict(limit=limit, ac_deadzone=deadzone, boost=boost)
    if detail:
        require(motion and burst, 'Detail requires motion and burst')
        params['detail'] = True
    if adaptive:
        params['adaptive'] = True
    encoder = ACEncoder(**params, motion=motion, burst=burst)
    profile = 'adaptive' if adaptive else 'detail' if detail else 'burst' if burst else 'motion'
    folder = out / (profile if motion else f'l{limit}-d{deadzone}-b{boost}')
    folder.mkdir()
    ref = out/'reference.i420'
    packets, hashes, keys, spill = [], [], [], []
    frozen = []
    with ref.open('rb') as src:
        for i in range(count):
            idx, tile, native, recon = encoder.encode(src.read(RAW_BYTES))
            if adaptive:
                frozen.append(encoder.frozen_bytes)
            if not idx:
                keys.append(i)
                spill.append(encoder.spill)
            hashes.append(sha256(recon).digest())
            packets.append(native)
            (folder/f'{i:04d}.tile').write_bytes(tile)
            if i % 25 == 0 or i+1 == count:
                print(scene, folder.name, i+1, len(native), 'bytes', flush=True)
        require(not src.read(1), 'Extra frames')
    write_ivf(folder/'stream.ivf', packets)
    result = measure(folder, ref, folder/'stream.ivf', 'AV02', count, scene=scene,
                     source='AV2 AC software model', keys=keys)
    with (folder/'decoded.i420').open('rb') as decoded:
        for i, h in enumerate(hashes):
            require(sha256(decoded.read(VISIBLE_BYTES)).digest() == h,
                    f'AVM reconstruction mismatch at {scene}/{folder.name}, frame {i}')
        require(not decoded.read(1), 'Extra AVM output')
    result.update(**params, dc_deadzone=encoder.deadzone, key_spill_bytes=spill,
                  stock_matching_frames=count)
    if motion:
        result.update(motion=True, inter_qindex=128)
    if burst:
        result.update(burst=True)
    if adaptive:
        result['frozen_tile_bytes'] = frozen
    (folder/'quality.json').write_text(json.dumps(result, indent=2)+'\n')
    print('AC_AVM_PASS', scene, folder.name, count, result['mbps_at_30fps'],
          result['mean_vmaf'], flush=True)
    return result


def rescore_neg(out):
    """Score the identical visible replay again, suppressing enhancement gain."""
    run = json.loads((out/'results.json').read_text())
    pairs = {'AV01': run['av1']}
    for trial in run['points']:
        p = trial['av2']
        pairs[f"l{p['limit']}-d{p['ac_deadzone']}-b{p['boost']}"] = p
    scores = {}
    for name, record in pairs.items():
        folder = out/name
        ref, decoded = folder/'visible.i420', folder/'decoded.i420'
        require(file_hash(ref) == record['visible_sha256'] == pairs['AV01']['visible_sha256']
                and file_hash(decoded) == record['decoded_visible_sha256'],
                f'Changed input or decode at {name}')
        path = folder/'neg.json'
        subprocess.run([find_vmaf(), '-q', '-r', ref, '-d', decoded, '-w', '1920', '-h', '1080',
                        '-p', '420', '-b', '8', '--threads', '4', '--json', '--model',
                        'version=vmaf_v0.6.1neg', '-o', path], check=True)
        result = json.loads(path.read_text())
        require(result['version'] == record['vmaf_version'] and
                len(result['frames']) == record['frames'], 'Unexpected VMAF CLI or frame count')
        values = []
        for i, frame in enumerate(result['frames']):
            value = float(frame['metrics']['vmaf'])
            require(frame['frameNum'] == i and 0 <= value <= 100, f'Bad NEG score at {i}')
            values.append(value)
        scores[name] = fmean(values)
        print('AC_NEG_PASS', out.name, name, scores[name], flush=True)
    (out/'neg.json').write_text(json.dumps(scores, indent=2)+'\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--scene', help='Label for paired scoring')
    parser.add_argument('--neg-existing', action='store_true',
                        help='Re-score an existing results directory with vmaf_v0.6.1neg')
    parser.add_argument('--clip', action='append', nargs=3,
                        metavar=('CAM6','START','COUNT'))
    parser.add_argument('--point', action='append', nargs=3, type=int,
                        metavar=('LIMIT','AC_DEADZONE','BOOST'))
    parser.add_argument('--jobs', type=int, default=1)
    args = parser.parse_args()
    if args.neg_existing:
        if args.scene or args.clip or args.point:
            parser.error('Pass only the results directory for --neg-existing')
        rescore_neg(args.output)
        return
    if not args.scene or not args.clip:
        parser.error('Specify --scene and at least one --clip')
    settings = args.point or [(25, 2, 0), (25, 3, 32)]
    require(all(0 <= limit <= 35 and 0 <= d <= 127 and b >= 0 for limit, d, b in settings),
            'Expected LIMIT in 0..35, AC_DEADZONE in 0..127 and BOOST >= 0')
    require(args.jobs > 0, 'Select at least one worker')
    require(len(set(map(tuple, settings))) == len(settings), 'Duplicate operating point')
    out = args.output
    out.mkdir(parents=True)
    archives, keys, count = extract(args.clip, out, args.scene)
    (out/'AV01').mkdir()
    with ProcessPoolExecutor(max_workers=args.jobs, mp_context=get_context("spawn")) as pool:
        trials = [pool.submit(point, out, args.scene, count, setting) for setting in settings]
        av1 = measure(out/'AV01', out/'reference.i420', out/'AV01.ivf', 'AV01', count,
                      scene=args.scene, source='archived adaptive cam6 FPGA bytes', keys=keys)
        result = dict(archives=archives, av1=av1, points=[])
        for trial in trials:
            av2 = trial.result()
            result['points'].append(dict(av2=av2, comparison=compare(av1, av2)))
    (out/'results.json').write_text(json.dumps(result, indent=2)+'\n')
    print('AC_COMPARE_PASS', args.scene, count, flush=True)


if __name__ == '__main__':
    main()
