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


def execute(folder, frames, *, profile=None):
    if frames < 30:
        raise ValueError('Run at least 30 pictures')
    folder.mkdir(parents=True)
    notebook = nbformat.read(CAMERA/'camera-av1-av2-live.ipynb', as_version=4)
    nbformat.validate(notebook)
    cell, = [c for c in notebook.cells if c.cell_type == 'code']
    if cell.source.count('frames = None') != 1:
        raise ValueError('Expected one frame limit')
    cell.source = cell.source.replace('frames = None', f'frames = {frames}')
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
    parser.add_argument('--profile', choices=PROFILES_BY_NAME, help='Check the observed CPR8 profile')
    args = parser.parse_args()
    execute(args.folder, args.frames, profile=PROFILES_BY_NAME.get(args.profile))
