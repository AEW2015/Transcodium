"""Run a finite physical cam8 notebook test, keeping outputs in a new local directory."""
import argparse
from base64 import b64decode
import json
from pathlib import Path
import sys

import nbformat
from nbclient import NotebookClient

CAMERA = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CAMERA/'host'))
from cam8 import PROFILES, PROFILES_BY_NAME


def execute(folder, frames, *, profile=None, low_latency=False):
    if frames < 30:
        raise ValueError('Run at least 30 pictures')
    folder.mkdir(parents=True)
    name = 'camera-av1-av2-low-latency.ipynb' if low_latency else 'camera-av1-av2-live.ipynb'
    notebook = nbformat.read(CAMERA/name, as_version=4)
    nbformat.validate(notebook)
    cell, = [c for c in notebook.cells if c.cell_type == 'code']
    default = 'frames = 600' if low_latency else 'frames = None'
    if cell.source.count(default) != 1:
        raise ValueError('Expected one frame limit')
    cell.source = cell.source.replace(default, f'frames = {frames}')
    cell.source += "\nimport json\nprint('CAM8_STATS', json.dumps(stats))"
    client = NotebookClient(notebook, timeout=120+frames//20,
        kernel_name=notebook.metadata.kernelspec.name, resources={'metadata': {'path': str(CAMERA)}})
    client.execute()
    nbformat.write(notebook, folder/'live.ipynb')
    panels = [item.data['image/jpeg'] for item in cell.outputs
              if 'image/jpeg' in item.get('data', {})]
    if len(panels) != 1:
        raise ValueError(f'Expected one updating JPEG panel, saw {len(panels)}')
    (folder/'preview.jpg').write_bytes(b64decode(panels[0]))
    lines = ''.join(item.text for item in cell.outputs if item.output_type == 'stream')
    stats, = [json.loads(line[11:]) for line in lines.splitlines() if line.startswith('CAM8_STATS ')]
    (folder/'stats.json').write_text(json.dumps(stats, indent=2)+'\n')
    if low_latency:
        import cv2
        clip = cv2.VideoCapture(stats['mp4'])
        try:
            if (not clip.isOpened() or abs(clip.get(cv2.CAP_PROP_FPS) - 30) > .001
                    or int(clip.get(cv2.CAP_PROP_FRAME_COUNT)) != frames):
                raise ValueError('Unexpected saved frame count or cadence')
            for i in range(frames):
                ok, image = clip.read()
                if not ok or image.shape != (478, 1280, 3):
                    raise ValueError(f'Missing or malformed MP4 panel at {i}')
            if clip.read()[0]:
                raise ValueError('Extra frames in the saved video')
        finally:
            clip.release()
    if stats['profile'] not in PROFILES or (profile is not None and stats['profile'] != profile):
        raise ValueError(f"Unexpected cam8 profile {stats['profile']:#010x}")
    for codec in ('av1', 'av2'):
        row = stats[codec]
        peak = row['peak_30_mbps']
        if peak is None or not 0 < 8*row['peak_packet_bytes']/1e6 <= peak <= 8*row['native_bytes']/1e6:
            raise ValueError(f'Invalid {codec} peak rate or packet size')
    if (stats['frames'] != frames or stats['score_error'] or stats['missing_ids'] or
            stats['scored_frames']+stats['score_skipped'] != frames or not stats['scored_live'] or
            stats['previews']+stats['preview_skipped'] != frames):
        raise ValueError(f'Incomplete live comparison {stats}')
    print(lines)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path, help='New local folder for camera output')
    parser.add_argument('--frames', type=int, default=300)
    parser.add_argument('--low-latency', action='store_true', help='Test the compact paired notebook')
    parser.add_argument('--profile', choices=PROFILES_BY_NAME, help='Check the observed CPR8 profile')
    args = parser.parse_args()
    execute(args.folder, args.frames, profile=PROFILES_BY_NAME.get(args.profile),
            low_latency=args.low_latency)
