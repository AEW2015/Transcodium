#!/usr/bin/env python3
"""Exercise a staged cam7 or dual-encoder cam8 PCIe BAR and requester offline."""
import argparse
from pathlib import Path
import re
from runpy import run_path
import subprocess
from tempfile import TemporaryDirectory

PORTS = Path(__file__).resolve().parents[1]
SU65 = PORTS / 'su65'
once = run_path(str(PORTS/'su45/paired/test_pcie.py'))['once']


def benches(src, *, cam8=False):
    # Verify the staged shell's exact result width, capacities and FOURCC.
    # Both paired images must reject the previous command on the wire.
    request = "32'h386d6163" if cam8 else "32'h376d6163"
    stale = "32'h376d6163" if cam8 else "32'h366d6163"
    shell = (src/'stream_platform.sv').read_text()
    params = re.search(r'pcie_queued_codec_transport #\((.*?)\) user_application', shell, re.S)[1]
    for item in (f'.INPUT_FOURCC({request})', '.RESULT_WIDTH(68)', '.INPUT_WIDTH(288)',
                 '.INPUT_CAPACITY_BEATS(131072)', '.CAPACITY_BEATS(131072)'):
        if params.count(item) != 1:
            raise ValueError(f'Unexpected platform parameter {item}')
    params = params.replace('BEATS(131072)', 'BEATS(LINES)')
    tb = (SU65/'transport/cam3_dma_tb.sv').read_text()
    marker = 'pcie_queued_codec_transport #('
    tb = tb[:tb.index(marker)] + marker + params + tb[tb.index(') dut ('):]
    tb = once(tb, "32'h336d6163", request)
    tb = once(tb, "32'h356d6163", stale)
    tb = once(tb, 'logic [7:0] av1_data', 'logic [67:0] av1_data')
    # The paired design emits 8-byte beats. Use these for all full lines,
    # and leave the existing byte-wise tests for deliberately short records.
    tb = once(tb, 'for (integer i=0; i<len; i++) begin', '''for (integer i=0; i<len; i+=(len == 32 ? 8 : 1)) begin''')
    tb = once(tb, 'av1_data = pixel(base+i);',
              "av1_data = len == 32 ? {4'd8,64'(line(base+i,8))} : {4'd1,56'd0,pixel(base+i)};")
    tb = once(tb, 'av1_last = last && i == len-1;', 'av1_last = last && i == (len == 32 ? 24 : len-1);')
    # Submit one descriptor at a time, then test overlapping reads separately.
    serial = once(tb, '        submit(1,4,32,DST);\n        launch();\n        feed(0,32,0);',
                  '        launch();\n        feed(0,32,0);')
    serial = once(serial, 'reap(0,67,0);', 'reap(0,67,0);\n        submit(1,4,32,DST);')
    yield serial, 131072
    yield serial, 2
    prefix = tb[:tb.index('    initial begin\n        repeat (3) tick();')]
    prefix = once(prefix, 'mmio(1,base+20,SRC[31:0]);', 'mmio(1,base+20,SRC[31:0]+4096*(seq&1));')
    prefix = once(prefix, 'mmio(0,20,seq+1);', 'mmio(0,20,expected_tail);')
    prefetch = (SU65/'fastdma/prefetch_test.svh').read_text()
    prefetch = once(prefetch, 'if (!hevc_valid || !hevc_last || av1_ready)',
                    "if (!hevc_valid || !hevc_last || av1_ready || hevc_data !== {32'd15,224'd0,REQUEST})")
    if cam8:
        # Reject a legacy AV1-only request in the second slot too.
        prefetch = once(prefetch, "32'hdeadbeef", "32'h366d6163")
    yield prefix + prefetch, 131072


def run(stage, *, cam8=False):
    name = 'cam8' if cam8 else 'cam7'
    top = f'{name}_dma_tb'
    src = stage.resolve() / 'platform'
    # Icarus needs an element-wise copy of this unpacked array.
    bar = once((src/'queued_codec_bar.sv').read_text(), 'cq[slot] <= cq_payload;',
               'for (int i=0; i<CQ_WORDS; i++) cq[slot][i] <= cq_payload[i];')
    with TemporaryDirectory(prefix=f'{name}-pcie-') as tmp:
        work = Path(tmp)
        (work/'bar.sv').write_text(bar)
        for text, lines in benches(src, cam8=cam8):
            (work/'tb.sv').write_text(text.replace('cam3', name))
            subprocess.run(['iverilog', '-g2012', '-s', top,
                            f'-P{top}.LINES={lines}', '-o', 'sim', 'bar.sv', 'tb.sv',
                            src/'queued_codec_cq_cc.sv', src/'pcie_queued_codec_transport.sv'],
                           check=True, cwd=work)
            subprocess.run(['vvp', 'sim'], check=True, cwd=work)
    print(f'{name.upper()}_PCIE_PASS')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage', type=Path, help='directory printed by build.sh scu200 stage')
    parser.add_argument('--cam8', action='store_true', help='require a dual AV1 + AV2 cam8 stage')
    args = parser.parse_args()
    run(args.stage, cam8=args.cam8)
