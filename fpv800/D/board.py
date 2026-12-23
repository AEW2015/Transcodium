"""Freeze the validated C transport experiment into an independent D build."""
from hashlib import sha256
from pathlib import Path
import runpy
import shutil

HERE = Path(__file__).resolve().parent
C = HERE.parent/'C'
SOURCE = C/'build/staged'
DEST = HERE/'build/staged'
RTL = DEST/'rtl'


def digest(p):
    return sha256(p.read_bytes()).hexdigest()


def stage():
    record = C/'build/map/inputs.sha256'
    if digest(record) != 'e61df502904a33dd87fd1c0777494041bbaa9b42401aa0e4c51499886704e879':
        raise ValueError('Unexpected C source manifest')
    for line in record.read_text().splitlines():
        expected, name = line.split()
        if digest(record.parent/name) != expected:
            raise ValueError(f'Stale C source {name}')
    for tree in ('rtl','fpga'):
        shutil.copytree(SOURCE/tree,DEST/tree,dirs_exist_ok=True)
    for f in (C/'build/map/inputs').glob('*.sv'):
        if f.name not in {'pcie_ep.sv','pll_250.sv'} and digest(RTL/f.name)!=digest(f):
            raise ValueError(f'Stale C staging {f.name}')
    latency = runpy.run_path(str(C/'latency/stage.py'))
    replace = latency['replace']
    p = RTL/'ingress_pair.sv'
    data = latency['ingress'](p.read_text())
    dynamic = (C/'latency/declarations.svh').read_text().split('    logic [7:0] word_index;')[0]
    data = replace(data,dynamic,"""    // Fixed transport schedule. Pixel data and reference storage are unchanged.
    localparam logic [7:0] pad_words = 8'd64;
    localparam logic [15:0] prefix_words = 16'd61440;
""")
    guard = '    always_ff @(posedge clk) if (!reset && out_valid) begin'
    data = replace(data,guard,'`ifdef VERILATOR\n'+guard)
    data = replace(data,'    end\nendmodule','    end\n`endif\nendmodule')
    if '$value$plusargs' in data or data.count('$fatal') != 3:
        raise ValueError('Unexpected verification instrumentation')
    p.write_text(data)
    print(digest(p),p)


if __name__ == '__main__':
    stage()
