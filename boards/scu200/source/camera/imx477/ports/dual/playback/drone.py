#!/usr/bin/env python3
"""Stage the opt-in drone profiles on a newly copied detail source tree."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path
from subprocess import run
import sys

from drone_av1 import prune


def change(s, before, after):
    if s.count(before) != 1:
        raise ValueError('Unexpected staged source near '+before)
    return s.replace(before, after)


def stage(root, q, cutoff):
    if q not in (80,104,128):
        raise ValueError('Unsupported key quantizer')
    path = root/'quant_lane.sv'
    path.write_bytes(prune(path.read_bytes(),cutoff))
    if q!=80:
        run([sys.executable, '-B', Path(__file__).with_name('drone_quant.py'),root,str(q)],check=True)
    adaptive = os.environ.get('CAM8_DRONE_ADAPTIVE') == '1'
    if adaptive:
        if q == 80:
            raise ValueError('Test adaptive coding with a context 1 key')
        run([sys.executable,'-B',Path(__file__).with_name('drone_adaptive.py'),root],check=True)
        pair = root.parent/'platform/stream_pair.sv'
        pair.write_text(change(pair.read_text(),".DETAIL(1'b1)) encoder (",
                               ".DETAIL(1'b1),.ADAPTIVE(1'b1)) encoder ("))
    path = root/'av2_ac_predict.sv'
    s = path.read_text()
    if q==80:
        # Keep high-amplitude coefficients across the scan. Suppress small
        # high-frequency terms on detailed keys. Leave the inter logic alone.
        s = change(s, 'wire [7:0] chosen = (key && capped == 1 && trim) ? 0 :',
            """wire [7:0] key_floor = pos <= 5 ? 2 : pos <= 14 ? 4 : 8;
    wire [7:0] chosen = (key && capped <= key_floor) ? 0 :""")
        s = change(s, 'wire use_extra = capped > 1 &&', 'wire use_extra = chosen != 0 &&')
    # If the 32 KiB store fills, the current key remains a full valid intra
    # picture. Never predict from an anchor that could not be stored.
    s = change(s,'output logic changed','output logic changed, spill_lost')
    s = change(s,'sampled <= key ? reduced : chosen;','sampled <= chosen;')
    s = change(s, '    wire write_extra =',"""    always_ff @(posedge clk) begin
        if (reset) spill_lost <= 0;
        else if (key && state == FETCH && chosen != reduced) spill_lost <= 1;
    end

    wire write_extra =""")
    path.write_text(s)
    path = root/'av2_stream.sv'
    s = change(path.read_text(), '    if (AC) begin : quality', """    wire spill_lost;
    if (AC) begin : quality""")
    s = change(s, '.ysum, .ac, .pressure,', '.ysum, .ac, .spill_lost, .pressure,')
    s = change(s, '    end else begin : coarse', """    end else begin : coarse
        assign spill_lost = 0;""")
    s = change(s, 'byte_key <= 0;', 'byte_key <= spill_lost;')
    path.write_text(s)
    config = dict(adaptive=adaptive,av1_key_cutoff=cutoff, av2_key_qindex=q, av2_spill_kib=32,
                  av2_rekey_incomplete=True, av2_key_pruning=q==80)
    if os.environ.get('CAM8_DRONE2') == '1':
        from hw.drone_profiles import BASELINE, PROFILES, TUNED, profile_id
        from drone2_av1 import apply as tune_av1
        from drone2_av2 import apply as tune_av2
        if profile_id(config) != BASELINE:
            raise ValueError('Stage drone 2 on a clean adaptive Q128 baseline')
        tune_av1(root)
        tune_av2(root)
        config = PROFILES[TUNED]
    (root.parent/'config.json').write_text(json.dumps(config,indent=2)+'\n')


if __name__=='__main__':
    p=ArgumentParser(description=__doc__)
    p.add_argument('rtl',type=Path)
    p.add_argument('q',type=int)
    p.add_argument('cutoff',type=int)
    a=p.parse_args()
    stage(a.rtl,a.q,a.cutoff)
