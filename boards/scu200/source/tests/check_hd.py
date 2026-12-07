"""Independently encode golden NV12 means and check an integrated UHD RTL run."""
import argparse
import json
import math
from pathlib import Path

from grid_model import encode
from hd_model import COLUMNS, HEIGHT, ROWS, WIDTH, flatten

from verify import capture_metrics, decoded_hashes, plane_hashes, require_equal

Y_SIZE = WIDTH * HEIGHT
SIZE = Y_SIZE * 3 // 2


def means(frame):
    values = []
    for row in range(ROWS):
        count = min(64, HEIGHT - 64*row)
        for column in range(COLUMNS):
            x = column*64
            y = row*64
            y_sum = sum(sum(frame[(y+i)*WIDTH+x:(y+i)*WIDTH+x+64]) for i in range(count))
            chroma = [frame[Y_SIZE + (y//2+i)*WIDTH+x:Y_SIZE + (y//2+i)*WIDTH+x+64]
                      for i in range(count//2)]
            values.append(((y_sum + 32*count)//(64*count),
                           (sum(sum(line[::2]) for line in chroma)+8*count)//(16*count),
                           (sum(sum(line[1::2]) for line in chroma)+8*count)//(16*count)))
    return values


def spatial_picture(model, current, previous, key, exact):
    packet, colors = key
    if previous is not None and all(abs(a-b) <= 32 for x, y in zip(current, previous)
                                    for a, b in zip(x, y)):
        inter_packet, inter_colors = model.encode(current, WIDTH, HEIGHT, previous)
        if not exact or len(inter_packet) < len(packet):
            return inter_packet, inter_colors, True
    return packet, colors, False


def reconstruction_hashes(yuv):
    uv = bytearray(Y_SIZE//2)
    uv[::2] = yuv[Y_SIZE:Y_SIZE+Y_SIZE//4]
    uv[1::2] = yuv[Y_SIZE+Y_SIZE//4:]
    return plane_hashes(yuv[:Y_SIZE] + uv, WIDTH, HEIGHT)


def continuous_reference(model, flatten_colors, playlist, frames):
    keys = [model.encode(current, WIDTH, HEIGHT) for current in playlist]
    previous = None
    history = {}
    pictures = []
    for index in range(frames):
        phase = index % len(playlist)
        reference = bytes(value for block in previous for value in block) if previous else b''
        state = (phase, reference)
        if state in history:
            begin = history[state]
            cycle = pictures[begin:]
            repeats, tail = divmod(frames-index, len(cycle))
            return pictures + cycle * repeats + cycle[:tail], begin, len(cycle)
        history[state] = index
        packet, previous, inter = spatial_picture(model, playlist[phase], previous, keys[phase], True)
        pictures.append((packet, reconstruction_hashes(flatten_colors(previous)), not inter))
    return pictures, None, None


def check_capture(av1, reference, expected, scaled, packets, manifest_path, capture_dir,
                  continuous=None):
    """Check native completion records against a repeated closed source playlist."""
    manifest = json.loads(manifest_path.read_text())
    run = json.loads((capture_dir / 'run.json').read_text())
    units = manifest['access_units']
    count = len(expected)
    codec = manifest.get('input_codec', 'hevc')
    # Current fixture manifests are already checked against the fixed UHD
    # geometry during preparation. Older manifests also record the dimensions.
    dimensions = manifest.get(codec, {'width': 2*WIDTH, 'height': 2*HEIGHT})
    if (len(units) != count or run['source_frames'] != count or run['frames'] < 2
            or manifest['time_base'] != [1, 30] or run['time_base'] != manifest['time_base']
            or run['input_sha256'] != manifest['input_sha256']
            or codec not in ('hevc', 'prores') or run.get('input_codec', 'hevc') != codec
            or (dimensions['width'], dimensions['height']) != (2*WIDTH, 2*HEIGHT)):
        raise ValueError('capture metadata does not match the HD reference playlist')
    require_equal(scaled, [unit['scaled'] for unit in units], 'scaled source reference')

    loops, tail = divmod(run['frames'], count)
    packet_records = packets * loops + packets[:tail]
    expected = expected * loops + expected[:tail]
    trace = {}
    with av1.open('rb') as stream:
        if continuous:
            pictures, begin, period = continuous(run['frames'])
            for index, (packet, _, _) in enumerate(pictures):
                if stream.read(len(packet)) != packet:
                    raise ValueError(f'HD AV1 bytes differ from the continuous model at picture {index}')
            packet_records = [(len(packet), key) for packet, _, key in pictures]
            expected = [hashes for _, hashes, _ in pictures]
            trace = {'av1_reference_cycle_start': begin, 'av1_reference_cycle_length': period,
                     'av1_keyframes': sum(key for _, _, key in pictures)}
        else:
            for loop in range(loops):
                if stream.read(len(reference)) != reference:
                    raise ValueError(f'HD AV1 bytes differ from the model at playlist repeat {loop}')
            tail_bytes = sum(size for size, _ in packets[:tail])
            if tail and stream.read(tail_bytes) != reference[:tail_bytes]:
                raise ValueError('HD AV1 bytes differ from the model at the final partial repeat')
        if stream.read(1):
            raise ValueError('HD AV1 capture has extra data after the last repeat')

    timestamps = [{'pts': run['first_pts'] + i} for i in range(run['frames'])]
    pace_fps = run.get('pace_fps') or 30
    timing = capture_metrics(capture_dir / 'packets.csv', timestamps, av1.stat().st_size, units,
                             packet_records, pace_fps=pace_fps)
    if run['paced'] != ('max_submit_lateness_ms' in timing):
        raise ValueError('capture pacing metadata disagrees with the recorded deadlines')
    timing['bitrate_bits_per_second'] = timing['bytes'] * 8 * pace_fps / run['frames']
    result = {'capture_mode': run['capture_mode'], 'frames': run['frames'], 'source_frames': count,
              'source_loops': run['frames'] / count, 'paced': run['paced'], 'input_sha256': run['input_sha256'],
              'host_process_cpu_s': run['host_process_cpu_ns'] / 1e9, 'timing': timing, **trace}
    return expected, result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("nv12", type=Path)
    p.add_argument("av1", type=Path)
    p.add_argument("count", type=int)
    p.add_argument("--spatial", action="store_true")
    p.add_argument("--spatial-inter", action="store_true")
    p.add_argument("--spatial-exact", action="store_true")
    p.add_argument("--report", type=Path)
    p.add_argument("--input-manifest", type=Path, help="source manifest from prepare_capture.py")
    p.add_argument("--capture-dir", type=Path, help="capture.py output directory with run.json and packets.csv")
    p.add_argument("--continuous-reference", action="store_true",
                   help="carry the AV1 LAST reference across source playlist repeats")
    args = p.parse_args()
    if (args.input_manifest is None) != (args.capture_dir is None):
        p.error('--input-manifest and --capture-dir must be used together')
    if args.continuous_reference and not (args.spatial and args.spatial_exact and args.capture_dir):
        p.error('--continuous-reference requires --spatial, --spatial-exact and capture metadata')
    if args.count < 1:
        p.error('the reference playlist must contain at least one picture')
    expected = []
    scaled = []
    packets = []
    previous = None
    bitstream = bytearray()
    split_error = baseline_error = baseline_bytes = 0
    all_key_bytes = all_key_error = 0
    picture_types = []
    playlist = []
    if args.spatial:
        import spatial_model
        import spatial_hd_model
    with args.nv12.open("rb") as source:
        for n in range(args.count):
            frame = source.read(SIZE)
            if len(frame) != SIZE:
                raise ValueError(f"missing complete frame {n}")
            if args.spatial:
                spatial_means = spatial_hd_model.means_of(frame)
                if args.continuous_reference:
                    playlist.append(spatial_means)
                key_packet, key_colors = spatial_model.encode(spatial_means, WIDTH, HEIGHT)
                reference = previous if args.spatial_inter or args.spatial_exact else None
                packet, colors, use_inter = spatial_picture(spatial_model, spatial_means, reference,
                                                           (key_packet, key_colors), args.spatial_exact)
                previous = colors
                picture_types.append("P" if use_inter else "I")
                yuv = spatial_hd_model.flatten(colors)
                key_yuv = spatial_hd_model.flatten(key_colors) if use_inter else yuv
                all_key_bytes += len(key_packet)
                all_key_error += sum((a-b)**2 for a, b in zip(frame[:Y_SIZE], key_yuv[:Y_SIZE]))
                baseline, whole, _ = encode(means(frame), None, WIDTH, HEIGHT)
                baseline_bytes += len(baseline)
                split_error += sum((a-b)**2 for a, b in zip(frame[:Y_SIZE], yuv[:Y_SIZE]))
                baseline_error += sum((a-b)**2 for a, b in zip(frame[:Y_SIZE], flatten(whole)[:Y_SIZE]))
            else:
                packet, previous, use_inter = encode(means(frame), previous, WIDTH, HEIGHT)
                yuv = flatten(previous)
            bitstream.extend(packet)
            if args.capture_dir:
                scaled.append(plane_hashes(frame, WIDTH, HEIGHT))
                packets.append((len(packet), not use_inter))
            expected.append(reconstruction_hashes(yuv))
    result = {}
    source_frames = len(expected)
    if args.capture_dir:
        def continued(frames):
            return continuous_reference(spatial_model, spatial_hd_model.flatten, playlist, frames)

        expected, result = check_capture(args.av1, bitstream, expected, scaled, packets,
                                         args.input_manifest, args.capture_dir,
                                         continued if args.continuous_reference else None)
    elif args.av1.read_bytes() != bitstream:
        raise ValueError("HD AV1 bytes do not match the independent model")
    for codec in ("libdav1d", "libaom-av1"):
        require_equal(decoded_hashes(args.av1, codec, WIDTH, HEIGHT), expected, codec)
    print(f"HD_SCALE_ENCODE_STOCK_DECODE_PASS frames={len(expected)} bytes={args.av1.stat().st_size}")
    if args.spatial:
        numerator = source_frames * Y_SIZE * 255**2
        result.update({
            "frames": len(expected), "split_obu_bytes": len(bitstream),
            "split_picture_types": picture_types, "split_all_key_obu_bytes": all_key_bytes,
            "whole_block_obu_bytes": baseline_bytes,
            "split_luma_psnr_db": 10 * math.log10(numerator/split_error) if split_error else "inf",
            "split_all_key_luma_psnr_db": 10 * math.log10(numerator/all_key_error) if all_key_error else "inf",
            "whole_block_luma_psnr_db": 10 * math.log10(numerator/baseline_error) if baseline_error else "inf",
        })
    if args.report:
        result.update(result="PASS", frames=len(expected), decoders=['libdav1d', 'libaom-av1'])
        args.report.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
