"""Check live VMAF and every displayed rate against a saved, continuously scored take."""
import argparse
import hashlib
import json
from pathlib import Path
from statistics import fmean
import sys
from time import monotonic, monotonic_ns, sleep

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'host'))
from av2_benchmark import packets, require
from av2_monitor import run
from cam7 import Picture, RAW_BYTES, TICKS


def verify(folder, batch):
    rows = json.loads((folder/'capture.json').read_text())['frames']
    scores = json.loads((folder/'scores.json').read_text())['frames']
    values = [row['metrics']['vmaf'] for row in scores]
    base = rows[0]['sensor_id']
    checked = []

    def replay():
        initial = monotonic()
        encoded = packets(folder/'av2.ivf', 'AV02', len(rows))
        with (folder/'reference.i420').open('rb') as src:
            for row, packet in zip(rows, encoded, strict=True):
                data = src.read(RAW_BYTES)
                require(hashlib.sha256(data).hexdigest() == row['raw_sha256'] and
                        hashlib.sha256(packet).hexdigest() == row['packet_sha256'], 'Bad source')
                sleep(max(0, initial+(row['ticks']-rows[0]['ticks'])/TICKS-monotonic()))
                now = monotonic_ns()
                yield Picture(row['sensor_id'], row['ticks'], row['key'], row['first_cycles'],
                              row['last_cycles'], row['qindex'], packet, data, now, now, row['layout'])

    def compare(sensor_id, value):
        require(sensor_id == base+len(checked), f'Score gap at {sensor_id}')
        require(abs(value-values[sensor_id-base]) < 1e-5, f'VMAF mismatch at {sensor_id}')
        checked.append(value)

    def check_panel(picture, *, sensor_id, mbps, fps, vmaf, lag, status='LIVE'):
        i = sensor_id-base
        if i:
            anchor = max(0, i-30)
            elapsed = (rows[i]['ticks']-rows[anchor]['ticks'])/TICKS
            size = sum(r['packet_bytes'] for r in rows[anchor+1:i+1])
            require(abs(mbps-8e-6*size/elapsed) < 1e-8 and abs(fps-(i-anchor)/elapsed) < 1e-8,
                    f'Wrong rate at {i}')
        if lag is not None:
            end = i-lag+1
            require(abs(vmaf-fmean(values[max(0,end-30):end])) < 1e-5, f'Wrong rolling score at {i}')
        if status == 'FINAL':
            require(lag == 0 and i == len(rows)-1, 'Missing tail scores')

    result = run(replay(), check_panel, batch=batch, on_score=compare)
    require(len(checked) == len(values) == result['frames'] and result['scored_live'] > 0,
            'Missing live scores')
    print('AV2_MONITOR_PASS', result)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('recording', type=Path)
    p.add_argument('--batch', type=int, default=6)
    args = p.parse_args()
    verify(args.recording, args.batch)
