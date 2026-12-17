"""Render the verified Calvillo AV1 Event / AV2 Pilot RTL capture at 10× slow motion.

python3 -B video.py CAPTURE_FOLDER OUTPUT.mp4 --decoder /path/to/avmdec
Requires FFmpeg with libdav1d, drawtext and libx264, plus DejaVu Sans.
The MP4 is a visualization. All metrics refer to the native streams at 30 fps.
"""
import argparse
import csv
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
from statistics import fmean
import struct
import subprocess
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
FONTS = Path('/usr/share/fonts/truetype/dejavu')
PANELS = [('AV01', 'Event', 'ffbf70'), ('AV02', 'Pilot', '55e4bc')]


def require(ok, message):
    if not ok:
        raise ValueError(message)


def load(path):
    return json.loads(path.read_text())


def digest(path):
    with path.open('rb') as f:
        return file_digest(f, 'sha256').hexdigest()


def verify(folder, tag, profile, capture, report, trace):
    rows = capture['rows'][tag]
    stats = report[tag]
    scores = load(folder/tag/'scores.json')
    n = capture['count']
    ivf = folder/f'{tag}.ivf'
    require(stats['model'] == 'vmaf_v0.6.1' and scores['version'] == stats['vmaf_version']
            and len(rows) == stats['frames'] == len(scores['frames']) == n
            and digest(ivf) == stats['ivf_sha256'], f'Invalid {tag} stream or score file')
    name = 'av' + tag[-1]
    with ivf.open('rb') as f:
        header = f.read(32)
        require(header[:4] == b'DKIF' and header[8:12] == tag.encode(), f'Invalid {tag} IVF')
        for i, (row, mode, score) in enumerate(zip(rows, trace, scores['frames'], strict=True)):
            length, _ = struct.unpack('<IQ', f.read(12))
            packet = f.read(length)
            require(int(mode['frame']) == i+1 and mode[name+'_profile'] == profile
                    and row['packet_sha256'] == mode[name+'_packet_sha256'] == sha256(packet).hexdigest()
                    and row['packet_bytes'] == len(packet) == length
                    and score['frameNum'] == i and 0 <= score['metrics']['vmaf'] <= 100,
                    f'Invalid {tag} profile, packet or score at frame {i+1}')
        require(not f.read(1), f'Extra packets in {tag}')
    values = [score['metrics']['vmaf'] for score in scores['frames']]
    size = sum(r['packet_bytes'] for r in rows)
    require(size == stats['native_bytes'] and abs(fmean(values)-stats['mean_vmaf']) < 1e-5
            and [i for i, r in enumerate(rows) if r['key']] == stats['key_indices'],
            f'Inconsistent {tag} summary')
    return size * 8e-6 * 30 / n, values


def text(label, x, y, size, color='f2f7ff', bold=True):
    font = FONTS / ('DejaVuSans-Bold.ttf' if bold else 'DejaVuSans.ttf')
    return (f"drawtext=fontfile={font}:text='{label}':x={x}:y={y}:fontsize={size}:"
            f"fontcolor=0x{color}:expansion=none")


def bar(x, y, width, height, color):
    return f'drawbox=x={x}:y={y}:w={width}:h={height}:color=0x{color}:t=fill'


def layout(capture, metrics, credit):
    n = capture['count']
    muted, sky = 'b3c9df', '81c5ff'
    filters = [
        text('SCU200    /    RTL SIMULATION', 48, 30, 28, sky),
        text('Calvillo, Mexico    •    1080p30', '(w-tw)/2', 32, 26, muted, False),
        text(f'{n/30:g} s source    •    10× slow motion', 'w-tw-48', 31, 26),
        bar(48, 85, 1824, 2, '304961'),
        bar(48, 800, 1824, 2, '304961'),
        bar(350, 850, 1522, 8, '304961'),
        text(f"Calvillo aerial footage by {credit['author']}    •    {credit['license']}    •    "
             "Resized, encoded and slowed", 48, 906, 22, muted, False),
        text('Full-resolution VMAF v0.6.1', 'w-tw-48', 906, 22, muted, False),
    ]
    for side, (tag, profile, accent) in enumerate(PANELS):
        x = 48 + side * 928
        rate, values = metrics[tag]
        filters.extend([
            bar(x, 119, 7, 47, accent),
            text('AV'+tag[-1], x+25, 120, 46),
            text(profile.upper(), x+150, 128, 35, accent),
            text('STREAM MEAN', x+424, 137, 20, muted),
            text(f'{rate:.3f} Mb/s', f'{x+896}-tw', 127, 35, accent),
            bar(x, 189, 896, 5, accent),
            text('PACKET', x+209, 740, 21, muted),
            text('FRAME VMAF', x+567, 740, 21, muted),
        ])
        for i, (row, score) in enumerate(zip(capture['rows'][tag], values, strict=True)):
            enable = f":enable='eq(n,{i})'"
            filters.extend([
                text('KEY' if row['key'] else 'INTER', x, 733, 34, accent)+enable,
                text(f"{row['packet_bytes']:,} B", x+318, 735, 30)+enable,
                text(f'{score:.2f}', f'{x+896}-tw', 729, 40)+enable,
            ])
    for i in range(n):
        # Evaluate frame labels at 3 fps before making ten identical 30 fps ticks.
        enable = f":enable='eq(n,{i})'"
        filters.append(text(f'FRAME   {i+1:02d} / {n:02d}', 48, 837, 30, sky)+enable)
        filters.append(bar(350, 850, max(1, round(1522*(i+1)/n)), 8, sky)+enable)
    return ('[0:v]scale=896:504:flags=lanczos[a];[1:v]scale=896:504:flags=lanczos[b];'
            '[a]pad=928:504:0:0:color=0x09121e[left];'
            '[left][b]hstack,pad=1920:960:48:194:color=0x09121e,' +
            ','.join(filters) + ',fps=30')


def ffmpeg(*args):
    subprocess.run(['ffmpeg', '-nostdin', '-loglevel', 'error', '-xerror', '-threads', '2',
                    *args], check=True)


def render(folder, output, decoder):
    capture, report = (load(folder/name) for name in ('capture.json', 'results.json'))
    with (folder/'frames.csv').open(newline='') as f:
        trace = list(csv.DictReader(f))
    n = capture['count']
    require(n == len(trace) == report['count'] and n > 0 and capture['scene'] == report['scene'] == 'town'
            and capture['source'] == report['source'] == 'cam8 Verilator playback simulation'
            and capture['simulator_sha256'] == report['simulator_sha256'], 'Expected paired town simulation')
    require(report['AV01']['visible_sha256'] == report['AV02']['visible_sha256']
            and all(a['raw_sha256'] == b['raw_sha256'] and a['sensor_id'] == b['sensor_id']
                    for a, b in zip(capture['rows']['AV01'], capture['rows']['AV02'], strict=True)),
            'Source frames differ')
    metrics = {tag: verify(folder, tag, mode, capture, report, trace) for tag, mode, _ in PANELS}
    credit = load(ROOT/'clips.json')['calvillo']
    source = (f"{credit['title']} by {credit['author']} · {credit['source_url']} · "
              f"{credit['license']} · {credit['license_url']} · Excerpt resized, encoded and slowed.")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        ffmpeg('-c:v', 'libdav1d', '-i', folder/'AV01.ivf', '-vf', 'crop=1920:1080:0:0',
               '-fps_mode', 'passthrough', '-threads', '1', '-pix_fmt', 'yuv420p', '-f', 'rawvideo', work/'AV01')
        subprocess.run([decoder, '--i420', '--output-bit-depth=8', '-o', work/'AV02', folder/'AV02.ivf'],
                       check=True)
        for tag, _, _ in PANELS:
            require((work/tag).stat().st_size == n*3110400 and
                    digest(work/tag) == report[tag]['decoded_visible_sha256'], f'Changed {tag} decode')
        graph = work/'layout.ffgraph'
        graph.write_text(layout(capture, metrics, credit))
        raw = ['-f', 'rawvideo', '-video_size', '1920x1080', '-framerate', '3', '-pix_fmt', 'yuv420p', '-i']
        ffmpeg(*raw, work/'AV01', *raw, work/'AV02', '-filter_complex_threads', '2',
               '-/filter_complex', graph, '-c:v', 'libx264', '-preset', 'veryfast', '-threads', '3',
               '-crf', '15', '-pix_fmt', 'yuv420p', '-metadata', 'comment='+source,
               '-metadata', 'title=SCU200 RTL simulation • AV1 Event and AV2 Pilot',
               '-movflags', '+faststart', '-y', output)
    print(f'PROFILE_VIDEO_PASS {n} source frames, {n/3:g} s replay, {output.stat().st_size} bytes')


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('capture_folder', type=Path)
    p.add_argument('output', type=Path)
    p.add_argument('--decoder', default=os.environ.get('AVM', 'avmdec'))
    args = p.parse_args()
    render(args.capture_folder, args.output, args.decoder)
