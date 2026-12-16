"""Save matched cam8 outputs and score every picture with the stock decoders."""
import argparse
from contextlib import ExitStack
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent/'host'))
from av2_benchmark import (COLOR, FILE, FRAME, RAW_BYTES, TICKS, compare, file_hash, measure, packets,
                           require, timing)
from av_bitrate import statistics
from av2_packet import packet as av2_packet
from cam8 import MOTION_PROFILES, PROFILES, PROFILES_BY_NAME, Parser, camera, recorded_profile

CODECS = ('AV01', 'AV02')


def simulation(directory, count):
    reader = Parser()
    with (directory/'input.i420').open('rb') as src:
        for i in range(count):
            picture = reader.parse((directory/f'{i}.cpr8').read_bytes(), 0)
            require(picture.raw == src.read(RAW_BYTES), f'Raw sample mismatch at {i}')
            require(picture.sensor_id == i+100 and picture.ticks == 6249107*i+321,
                    f'Bad simulated metadata at {i}')
            for item in (picture.av1, picture.av2):
                require(0 < item.first_cycles < RAW_BYTES//4 < item.last_cycles,
                        f'Expected streaming entropy at {i}')
            yield picture
        require(not src.read(1), 'Extra RTL input')


def save(out, scene, count, source, origin, image=None, *, buffer=False):
    """Write the manifest last. Never turn a partial capture into a test result."""
    image_digest = file_hash(image) if image else None
    out.mkdir(parents=True)
    if buffer:
        # Optional finite benchmark only. No hashing or disk writes on
        # the two-slot driver path. The notebook never records a take.
        source = list(source)
    profile = None
    rows = {codec: [] for codec in CODECS}
    with ExitStack() as stack:
        raw = stack.enter_context((out/'reference.i420').open('xb'))
        writers = {}
        for codec in CODECS:
            stream = stack.enter_context((out/f'{codec}.ivf').open('xb'))
            stream.write(FILE.pack(b'DKIF', 0, FILE.size, codec.encode(),
                                   1920, 1088, 30, 1, count, 0))
            writers[codec] = stream
        for i, pic in enumerate(source):
            if profile is None:
                profile = pic.profile
            require(pic.profile == profile and profile in PROFILES, 'Mixed or unknown CPR8 profile')
            raw.write(pic.raw)
            raw_hash = sha256(pic.raw).hexdigest()
            for codec, packet in zip(CODECS, (pic.av1, pic.av2), strict=True):
                stream = writers[codec]
                stream.write(FRAME.pack(len(packet.packet), i))
                stream.write(packet.packet)
                rows[codec].append(dict(sensor_id=pic.sensor_id, ticks=pic.ticks,
                    key=packet.key, first_cycles=packet.first_cycles, last_cycles=packet.last_cycles,
                    tile_bytes=packet.tile_bytes, packet_bytes=len(packet.packet),
                    raw_sha256=raw_hash, packet_sha256=sha256(packet.packet).hexdigest(),
                    dma_to_packet_ns=(pic.packet_ns-pic.completed_ns if image else None)))
            rows['AV02'][-1]['profile'] = pic.profile
    require(all(len(r) == count for r in rows.values()), 'Incomplete cam8 run')
    data = dict(format='CPR8', profile=profile, clock_hz=TICKS, color=COLOR,
                source=origin, scene=scene, count=count, rows=rows,
                supplied_image_sha256=image_digest)
    (out/'capture.json').write_text(json.dumps(data, indent=2)+'\n')


def check_ivf(file, codec, reference, offset, count):
    with reference.open('rb') as src:
        total = FILE.unpack(src.read(FILE.size))[-2]
    require(0 <= offset <= total-count, 'Reference window outside IVF')
    encoded = iter(packets(file, codec, count))
    for i, expected in enumerate(packets(reference, codec, total)):
        if offset <= i < offset+count:
            require(next(encoded) == expected, f'{codec} native mismatch on frame {i-offset}')
    return dict(ivf_sha256=file_hash(reference), offset=offset, packets=count)


def score(out, expected, offset=0, *, expected_profile=None):
    data = json.loads((out/'capture.json').read_text())
    require((data['format'], data['clock_hz'], data['color']) ==
            ('CPR8', TICKS, COLOR), 'Unexpected CPR8 format')
    profile = recorded_profile(data)
    require(expected_profile is None or expected_profile == profile,
            f'Unexpected CPR8 profile {profile:#010x}')
    count = data['count']
    summary = {k: v for k,v in data.items() if k != 'rows'}
    rows = data['rows']
    for a,b in zip(*[rows[k] for k in CODECS], strict=True):
        require(all(a[k] == b[k] for k in ('sensor_id','ticks','raw_sha256')), 'Unpaired capture')
    # An edited profile cannot silently relabel a Q80 recording as Q128.
    # Recreate the native headers using the actual key schedule before scoring.
    motion = profile in MOTION_PROFILES
    index = None
    for i, (row, native) in enumerate(zip(rows['AV02'], packets(out/'AV02.ivf', 'AV02', count),
                                          strict=True)):
        require(row['key'] or index is not None, 'First AV2 packet must be a key')
        index = 0 if row['key'] else index+1
        size = row['tile_bytes']
        require(0 < size < len(native) and
                av2_packet(native[-size:], index, ac=True, motion=motion) == native,
                f'AV2 packet and CPR8 profile disagree at frame {i}')
    windows = {}
    for codec, reference in zip(CODECS, expected, strict=True):
        records = rows[codec]
        require(len(records) == count, 'Wrong number of records')
        ivf = out/f'{codec}.ivf'
        keys = [i for i,r in enumerate(records) if r['key']]
        folder = out/codec
        folder.mkdir(exist_ok=True)
        result = measure(folder, out/'reference.i420', ivf, codec, count, scene=data['scene'],
                         source=data['source'], keys=keys, rows=records)
        values = [item['metrics']['vmaf'] for item in
                  json.loads((folder/'scores.json').read_text())['frames']]
        result['min_vmaf'] = min(values)
        result['frames_above_90'] = sum(v > 90 for v in values)
        if reference is not None:
            result['matched'] = check_ivf(ivf, codec, reference, offset, count)
        if data['supplied_image_sha256']:
            result['timing'] = timing(records)
        if count >= 30 and len(keys) < count:
            result['variation'], windows[codec] = statistics(([r['packet_bytes'] for r in records], set(keys)))
        summary[codec] = result
        print(codec, count, 'keys', keys, 'Mbps', result['mbps_at_30fps'],
              'VMAF', round(result['mean_vmaf'],4), flush=True)
    summary['comparison'] = compare(*[summary[k] for k in CODECS])
    if len(windows) == 2:
        summary['comparison'].update(windows=len(windows['AV01']),
            av2_smaller_windows=sum(n2 < n1 for n1,n2 in
                                    zip(windows['AV01'], windows['AV02'], strict=True)))
    (out/'results.json').write_text(json.dumps(summary, indent=2)+'\n')
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--scene', default='chart')
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--camera', type=Path, metavar='CAM8_PDI', help='Acquire from J31 and log the supplied image hash')
    mode.add_argument('--sim', type=Path, help='Directory with input.i420 and numbered .cpr8 records')
    mode.add_argument('--rescore', action='store_true')
    parser.add_argument('--frames', type=int, default=500, help='Number of live pictures')
    parser.add_argument('--device')
    parser.add_argument('--profile', choices=PROFILES_BY_NAME, help='Check the observed CPR8 profile')
    parser.add_argument('--buffer', action='store_true',
                        help='Buffer the finite test in host RAM before writing, about 3.3 MB per frame')
    parser.add_argument('--av1', type=Path, help='Byte-check against AV01 IVF')
    parser.add_argument('--av2', type=Path, help='Byte-check against AV02 IVF')
    parser.add_argument('--offset', type=int, default=0, help='Common starting index in reference files')
    args = parser.parse_args()
    if args.sim:
        count, rem = divmod((args.sim/'input.i420').stat().st_size, RAW_BYTES)
        require(count >= 3 and rem == 0, 'Need at least three complete pictures')
        save(args.output, args.scene, count, simulation(args.sim, count), 'cam8 Verilator')
    elif args.camera:
        require(args.frames >= 3, 'Need at least three camera pictures')
        save(args.output, args.scene, args.frames, camera(args.frames, device=args.device),
             'J31 cam8 FPGA', args.camera, buffer=args.buffer)
    result = score(args.output, (args.av1, args.av2), args.offset,
                   expected_profile=PROFILES_BY_NAME.get(args.profile))
    if args.camera:
        print(result['AV02']['timing'])


if __name__ == '__main__':
    main()
