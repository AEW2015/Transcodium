"""Stage the native 360/480 LAST variant for verification and Radiant."""
import hashlib
from pathlib import Path
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
B = HERE.parent / 'B'
DEST = HERE / 'build' / 'staged'
RTL = DEST / 'rtl'


def substitute(path, old, new):
    text = path.read_text()
    if text.count(old) != 1:
        raise ValueError(f'expected one {old!r} in {path}')
    path.write_text(text.replace(old, new))


def stage():
    for tree in ('rtl', 'fpga'):
        shutil.copytree(ROOT / tree, DEST / tree, dirs_exist_ok=True)
    # B's generator locates the baseline RTL two levels above itself.
    # Run a local copy against a clean staged baseline so B is untouched.
    local = DEST / 'branches/B'
    local.mkdir(parents=True, exist_ok=True)
    shutil.copy(B / 'stage.py', local)
    subprocess.run([sys.executable, '-B', local / 'stage.py'], check=True)
    for p in (local/'gen/last_worker.sv', local/'gen/last_stream.sv', B/'fpv_last.sv'):
        shutil.copy(p, RTL)
    recorded = {
        'last_stream.sv': '4b1c0f24bdd91301838bf286cf3b9386d6d27143c674a664d2380bc776a0b83a',
        'last_worker.sv': 'f7bb3cc6ae676f7683efca8947aa442f0ba673adf89ef4d5c8b4ce174aef5c7f',
        'fpv_last.sv': 'f701e4cce471fc3eb34121bccc6e0dfd646cd76ccd4e2187fd5e44f0cbe9b69c',
    }
    for name, digest in recorded.items():
        if hashlib.sha256((RTL/name).read_bytes()).hexdigest() != digest:
            raise ValueError(f'{name} differs from measured B')
    ram = HERE / 'last_ram.sv'
    ingress = HERE / 'ingress.svh'
    if not ram.is_file() or not ingress.is_file():
        raise FileNotFoundError('need last_ram.sv and ingress.svh')
    shutil.copy(ram, RTL)
    p = RTL / 'ingress_pair.sv'
    original = p.read_text()
    p.write_text(original[:original.index('    localparam logic [1:0] HOST')] + ingress.read_text())
    substitute(RTL/'strip_store.sv', 'input logic clk, reset,',
               'input logic clk, reset, input logic [12:0] blocks,')
    substitute(RTL/'strip_store.sv', 'filled == 8160', 'filled == blocks')
    substitute(RTL/'dma_bench_wide.sv', '!write_large;', '!write_large && !pilot_meta && !split;')
    keep = ['ingress_pair', 'strip_store', 'stream_cdc', 'result_cdc', 'lpc7_encode',
            'pilot_cdc', 'pilot_packets', 'pilot_spool', 'last_ram']
    sources = [x+'.sv' for x in keep] + [Path(x).name for x in (B/'sources.f').read_text().splitlines()]
    (RTL/'rtl.f').write_text(''.join(f'{x}\n' for x in sources))
    print(f'Staged {len(sources)} encoder sources in {RTL}')


if __name__ == '__main__':
    stage()
