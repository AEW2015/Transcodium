"""Record cam7 pairs and compare exact I420 replays at native codec rates."""
from hashlib import sha256
import json
from math import ceil, isfinite
from pathlib import Path
from statistics import fmean
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic

from cam7 import (FILE, FRAME, RAW_BYTES, TICKS, TILE_AC, TILE_DC, VISIBLE_BYTES, camera,
                  crop, ivf_header)
from check_paired_monitor import check, ffmpeg, require
from score_fpga_av1 import MODEL, file_hash, find_vmaf

AVM = Path(__file__).resolve().parents[6] / 'codecs/av2/tools/build/bin'
COLOR = '1920x1080 I420 8-bit BT.709 limited'


def decoder():
    binary = AVM / 'avmdec'
    require(binary.is_file() and (AVM/'avmdec.sha256').is_file(),
            'Run codecs/av2/tools/build-avm.sh from the repository root')
    require(file_hash(binary) == (AVM/'avmdec.sha256').read_text().split()[0],
            'AVM binary differs from the recorded build')
    help_text = subprocess.check_output([binary, '--help'], stderr=subprocess.STDOUT, text=True)
    require('AV2 Decoder 1.0.0' in help_text, 'Need stock AVM v1.0.0')
    return binary


def pct(values, probability):
    return sorted(values)[max(0, ceil(len(values) * probability) - 1)]


def latency(values):
    times = list(values)
    return dict(p50=pct(times, .5), p95=pct(times, .95), peak=max(times))


def timing(rows):
    require(len(rows) >= 2 and rows[0]['key'], 'Need a key followed by one or more pictures')
    for i, row in enumerate(rows):
        require(row['sensor_id'] == rows[0]['sensor_id'] + i and
                (not i or row['ticks'] > rows[i-1]['ticks']), f'ID or timestamp gap at {i}')
    elapsed = (rows[-1]['ticks']-rows[0]['ticks']) / TICKS
    sizes = [row['packet_bytes'] for row in rows]
    return dict(sensor_fps=(len(rows)-1)/elapsed, missing_ids=0,
                first_id=rows[0]['sensor_id'], last_id=rows[-1]['sensor_id'],
                interval_mbps=8e-6 * sum(sizes[1:]) / elapsed,
                first_word_to_first_entropy_ms=latency(row['first_cycles']*1000/TICKS for row in rows),
                first_word_to_last_entropy_ms=latency(row['last_cycles']*1000/TICKS for row in rows),
                dma_to_packet_ms=latency(row['dma_to_packet_ns']*1e-6 for row in rows))


def capture_layout(manifest):
    """Legacy CPR7 manifests predate layout 3 and describe the DC encoder."""
    layout = manifest.get('layout', TILE_DC)
    require(layout in (TILE_DC, TILE_AC) and
            all(row.get('layout', TILE_DC) == layout for row in manifest['frames']),
            'Unsupported or inconsistent CPR7 layout')
    return layout


def record(folder, scene, *, frames=500, device=None, image=None):
    """Persist only validated consecutive pairs. An interrupted run has no manifest."""
    require(frames >= 2 and scene.strip(), 'Need at least two pictures and a scene label')
    image_sha256 = file_hash(Path(image)) if image is not None else None
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=False)
    rows = []
    with (folder/'reference.i420').open('xb') as raw, (folder/'av2.ivf').open('xb') as stream:
        stream.write(ivf_header(frames))
        for i, f in enumerate(camera(frames, paired=True, device=device)):
            raw.write(f.raw)
            stream.write(FRAME.pack(len(f.packet), i))
            stream.write(f.packet)
            rows.append(dict(sensor_id=f.sensor_id, ticks=f.ticks, key=f.key, layout=f.layout,
                             first_cycles=f.first_cycles, last_cycles=f.last_cycles, qindex=f.qindex,
                             dma_to_packet_ns=f.packet_ns-f.completed_ns, packet_bytes=len(f.packet),
                             raw_sha256=sha256(f.raw).hexdigest(), packet_sha256=sha256(f.packet).hexdigest()))
    require(len(rows) == frames, 'Incomplete cam7 capture')
    summary = timing(rows)
    manifest = dict(format='CPR7', layout=rows[0]['layout'], scene=scene, clock_hz=TICKS,
                    color=COLOR, frames=rows,
                    supplied_image_sha256=image_sha256)
    summary['layout'] = capture_layout(manifest)
    (folder/'capture.json').write_text(json.dumps(manifest, indent=2)+'\n')
    return summary


def packets(ivf, codec, count):
    """Validate a nominal-rate replay IVF. Yield one native temporal unit per picture."""
    expected = FILE.pack(b'DKIF', 0, FILE.size, codec.encode(), 1920, 1088, 30, 1, count, 0)
    with ivf.open('rb') as src:
        require(src.read(FILE.size) == expected, 'Unexpected IVF header, codec, clock or frame count')
        for i in range(count):
            prefix = src.read(FRAME.size)
            require(len(prefix) == FRAME.size, f'Missing IVF packet {i}')
            size, pts = FRAME.unpack(prefix)
            require(0 < size <= 4*1024*1024 and pts == i, f'Bad size or PTS at {i}')
            payload = src.read(size)
            require(len(payload) == size, f'Truncated packet {i}')
            yield payload
        require(not src.read(1), 'Unexpected extra IVF data')


def visible(source, dest, count, rows=None):
    with source.open('rb') as src, dest.open('wb') as out:
        for i in range(count):
            raw = src.read(RAW_BYTES)
            if rows is not None:
                require(sha256(raw).hexdigest() == rows[i]['raw_sha256'], f'Input hash mismatch at {i}')
            out.write(crop(raw))
        require(not src.read(1), 'Extra input pictures')


def measure(folder, reference, ivf, codec, count, *, scene, source, keys=None, rows=None):
    """One continuous stock decode and one visible VMAF pass. Retain the display pair."""
    require(codec in ('AV01', 'AV02') and count >= 1, 'Bad codec or picture count')
    require(keys is None or (keys and keys[0] == 0 and keys == sorted(set(keys))
                              and keys[-1] < count), 'Invalid keyframe index list')
    sizes = []
    for i, packet in enumerate(packets(ivf, codec, count)):
        if rows is not None:
            require(len(packet) == rows[i]['packet_bytes'] and
                    sha256(packet).hexdigest() == rows[i]['packet_sha256'], f'Packet mismatch at {i}')
        sizes.append(len(packet))
    ref, decoded = folder/'visible.i420', folder/'decoded.i420'
    visible(reference, ref, count, rows)
    with TemporaryDirectory(dir=folder) as tmp:
        padded = Path(tmp)/'out.i420'
        command = ([decoder(), '--i420', '--output-bit-depth=8', '-o', padded, ivf] if codec == 'AV02'
                   else [ffmpeg(), '-nostdin', '-v', 'error', '-xerror', '-c:v', 'libdav1d', '-i', ivf,
                         '-fps_mode', 'passthrough', '-pix_fmt', 'yuv420p', '-f', 'rawvideo', padded])
        start = monotonic()
        subprocess.run(command, check=True)
        decode_fps = count/(monotonic()-start)
        if codec == 'AV02' and padded.stat().st_size == count*VISIBLE_BYTES:
            padded.replace(decoded)  # AVM applied the sequence cropping window
        else:
            require(padded.stat().st_size == count*RAW_BYTES, 'Unexpected coded picture format or count')
            visible(padded, decoded, count)
    report = folder/'scores.json'
    subprocess.run([find_vmaf(), '-q', '-r', ref, '-d', decoded, '-w', '1920', '-h', '1080',
                    '-p', '420', '-b', '8', '--threads', '4', '--json', '--model',
                    f'version={MODEL}', '-o', report], check=True)
    output = json.loads(report.read_text())
    values = []
    for i, f in enumerate(output['frames']):
        score = float(f['metrics']['vmaf'])
        require(f['frameNum'] == i and isfinite(score) and 0 <= score <= 100, f'Bad VMAF at {i}')
        values.append(score)
    require(len(values) == count, 'Incomplete VMAF report')
    return dict(codec=codec, source=source, scene=scene, color=COLOR, frames=count, model=MODEL,
                vmaf_version=output['version'], visible_sha256=file_hash(ref),
                reference_sha256=file_hash(reference), ivf_sha256=file_hash(ivf),
                decoder_sha256=file_hash(Path(command[0])), decoded_visible_sha256=file_hash(decoded),
                native_bytes=sum(sizes), peak_bytes=max(sizes), key_indices=keys,
                mbps_at_30fps=sum(sizes)*240e-6/count, mean_vmaf=fmean(values), p05_vmaf=pct(values, .05),
                worst_index=values.index(min(values)), decode_wall_fps=decode_fps)


def score(folder):
    folder = Path(folder)
    capture = json.loads((folder/'capture.json').read_text())
    require(capture['format'] == 'CPR7' and capture['clock_hz'] == TICKS and capture['color'] == COLOR,
            'Need a cam7 paired recording')
    layout = capture_layout(capture)
    rows = capture['frames']
    summary = timing(rows)
    keys = [i for i, f in enumerate(rows) if f['key']]
    result = measure(folder, folder/'reference.i420', folder/'av2.ivf', 'AV02', len(rows),
                     scene=capture['scene'], source='J31 cam7 FPGA', rows=rows, keys=keys)
    result.update(summary, layout=layout, qindex=rows[0]['qindex'], supplied_image_sha256=capture['supplied_image_sha256'])
    (folder/'quality.json').write_text(json.dumps(result, indent=2)+'\n')
    return result


def adaptive(folder, scene):
    """Re-decode a complete adaptive cam6 recording with its original checks."""
    folder = Path(folder)
    profile = json.loads((folder/'profile.json').read_text())
    live = json.loads((folder/'live.json').read_text())
    require(profile == dict(adaptive=True, cutoff_tag=0x8038) and live['camera_format'] == 'cam6',
            'Expected an adaptive cam6 recording')
    checked = check(folder)
    require(checked['passed'], 'AV1 continuous and live VMAF disagree')
    manifest = json.loads((folder/'manifest.json').read_text())
    count = checked['frames']
    digest = sha256()
    with (folder/manifest['reference_path']).open('rb') as src:
        for _ in range(count):
            digest.update(crop(src.read(RAW_BYTES)))
    return dict(codec='AV01', source='J31 cam6 adaptive FPGA', scene=scene, color=COLOR, frames=count,
                model=MODEL, vmaf_version=checked['vmaf_version'], visible_sha256=digest.hexdigest(),
                reference_sha256=checked['reference_sha256'], ivf_sha256=checked['ivf_sha256'],
                mean_vmaf=checked['continuous_vmaf_mean'], p05_vmaf=live['p05_vmaf'],
                mbps_at_30fps=checked['av1_bytes']*240e-6/count, sensor_fps=checked['sensor_fps'],
                native_bytes=checked['av1_bytes'], missing_ids=0)


def adaptive_replay(directory, scene):
    """Check the adaptive AV1 model run from verify/av1_sweep.py on a cam7 take."""
    directory = Path(directory)
    report = json.loads((directory/'report.json').read_text())
    profile = report['profiles']['combined']
    folder = directory/'combined'
    ivf = folder/'output.ivf'
    count = report['frames']
    require(file_hash(ivf) == profile['ivf_sha256'] and
            file_hash(directory/'reference.yuv') == report['visible_sha256'],
            'Changed AV1 recording or visible replay input')
    sizes = [len(p) for p in packets(ivf, 'AV01', count)]
    require(profile['matched_dav1d'] == count and profile['bytes'] == sum(sizes),
            'AV1 decoder or native byte mismatch')
    scored = json.loads((folder/'score.json').read_text())
    values = []
    for i, row in enumerate(scored['frames']):
        value = row['metrics']['vmaf']
        require(row['frameNum'] == i and 0 <= value <= 100, f'Invalid AV1 replay score at {i}')
        values.append(value)
    require(len(values) == count and abs(fmean(values)-profile['mean_vmaf']) <= 1e-5 and
            pct(values, .05) == profile['p05_vmaf'], 'Incomplete or inconsistent AV1 scores')
    return dict(codec='AV01', source='adaptive AV1 model', scene=scene, color=COLOR, frames=count,
                model=MODEL, vmaf_version=scored['version'], visible_sha256=report['visible_sha256'],
                reference_sha256=report['input_sha256'], ivf_sha256=profile['ivf_sha256'],
                oracle_sha256=report['oracle_sha256'], source_sha256=report['source_sha256'],
                mean_vmaf=fmean(values), p05_vmaf=pct(values, .05), key_indices=profile['key_indices'],
                mbps_at_30fps=sum(sizes)*240e-6/count, native_bytes=sum(sizes), peak_bytes=max(sizes))


def compare(av1, av2):
    """Refuse different sensor takes, reordered clips, or incompatible scoring."""
    require((av1['codec'], av2['codec']) == ('AV01', 'AV02'), 'Expected AV1 then AV2')
    for field in ('scene', 'color', 'frames', 'model', 'vmaf_version', 'visible_sha256', 'reference_sha256'):
        require(av1[field] == av2[field], f'Unmatched inputs or scoring at {field}')
    return dict(scene=av2['scene'], av1=av1['source'], av2=av2['source'],
                rate_change_pct=100*(av2['native_bytes']/av1['native_bytes']-1),
                vmaf_change=av2['mean_vmaf']-av1['mean_vmaf'])


def estimate_at_rate(av1, points):
    """Linear interpolation only between measured AV2 rates on identical input."""
    by_size = {}
    for point in points:
        compare(av1, point)
        size = point['native_bytes']
        if size in by_size and point['mean_vmaf'] != by_size[size]:
            raise ValueError('Ambiguous AV2 quality at the same rate')
        by_size[size] = point['mean_vmaf']
    target = av1['native_bytes']
    if target in by_size:
        return by_size[target]
    sizes = sorted(by_size)
    for lo, hi in zip(sizes, sizes[1:]):
        if lo < target < hi:
            return by_size[lo] + (target-lo)/(hi-lo) * (by_size[hi]-by_size[lo])
    return None


def preview(folder, index):
    import cv2
    import numpy as np
    from live_quality import comparison_pixels
    def read(name):
        with (Path(folder)/name).open('rb') as stream:
            stream.seek(index*VISIBLE_BYTES)
            raw = stream.read(VISIBLE_BYTES)
            require(len(raw) == VISIBLE_BYTES, 'Incomplete preview picture')
            return raw
    pair = comparison_pixels(read('visible.i420'), read('decoded.i420'), planar_input=True)
    ok, jpeg = cv2.imencode('.jpg', np.hstack(pair))
    require(ok, 'JPEG preview failed')
    return jpeg.tobytes()
