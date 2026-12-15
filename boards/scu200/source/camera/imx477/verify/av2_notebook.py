"""Opt-in physical cam7 notebook smoke test with a bounded local IVF client."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from http.client import HTTPConnection
import json
from pathlib import Path
import shutil
import subprocess
import sys
from time import monotonic, sleep

import nbformat
from nbclient import NotebookClient

CAMERA = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CAMERA/'host'))
from av2_benchmark import decoder
from cam7 import FILE, FRAME, ivf_header


def receive(path, port):
    start = monotonic()
    while True:
        client = HTTPConnection('127.0.0.1', port, timeout=10)
        try:
            client.request('GET', '/live.ivf')
            break
        except ConnectionRefusedError:
            client.close()
            if monotonic() - start > 20:
                raise
            sleep(.02)
    with client.getresponse() as response, path.open('xb') as out:
        if response.status != 200 or response.getheader('Content-Type') != 'video/x-ivf':
            raise ValueError('Unexpected loopback server')
        shutil.copyfileobj(response, out)
    client.close()


def run(args):
    work = args.output.resolve()
    work.mkdir(parents=True)
    path = work/'loopback.ivf'
    decoder_path = decoder()
    notebook = nbformat.read(CAMERA/'camera-av2-low-latency.ipynb', as_version=4)
    code = [cell for cell in notebook.cells if cell.cell_type == 'code']
    setup, stream = code
    setup.source += f'\nframes = {args.frames}\nshow = {not args.no_preview}\nport = {args.port}\n'
    stream.source += f'\nimport json\nPath({str(work/"stats.json")!r}).write_text(json.dumps(stats, indent=2))'
    runner = NotebookClient(notebook, timeout=60+args.frames//15, kernel_name='python3',
                            resources={'metadata': {'path': str(CAMERA)}})
    with ThreadPoolExecutor(max_workers=1) as pool:
        client = pool.submit(receive, path, args.port)
        runner.execute()
        client.result()
    stats = json.loads((work/'stats.json').read_text())
    print(stats, flush=True)
    count = size = 0
    with path.open('rb') as data:
        if data.read(FILE.size) != ivf_header():
            raise ValueError('Invalid live IVF header')
        while prefix := data.read(FRAME.size):
            length, pts = FRAME.unpack(prefix)
            if pts != count or not 0 < length < 4194304 or len(data.read(length)) != length:
                raise ValueError(f'Malformed packet at {count}')
            count += 1
            size += length
    if count != args.frames or size != stats['native_bytes'] or stats['missing_ids']:
        raise ValueError(f'Incomplete live transport, {count} frames and {size} bytes')
    # Count the decoded output bytes without saving another raw camera recording.
    cmd = [decoder_path, '--i420', '--output-bit-depth=8', '-o', '-', path]
    with subprocess.Popen(cmd, stdout=subprocess.PIPE) as child:
        visible = sum(len(chunk) for chunk in iter(lambda: child.stdout.read(1024*1024), b''))
        if child.wait() or visible != count*1920*1080*3//2:
            raise ValueError(f'Bad AVM output length {visible}')
    stats.update(loopback_frames=count, loopback_visible_bytes=visible,
                 loopback_ivf_sha256=sha256(path.read_bytes()).hexdigest())
    (work/'verified.json').write_text(json.dumps(stats, indent=2)+'\n')
    print('AV2_NOTEBOOK_PASS', count, size, flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--frames', type=int, default=1800)
    parser.add_argument('--port', type=int, default=8767)
    parser.add_argument('--no-preview', action='store_true')
    run(parser.parse_args())
