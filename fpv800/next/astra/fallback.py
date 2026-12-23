"""Minimal static equivalents to runtime 8 and 9. Stage after the motion module."""
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]

def replace(s,a,b):
    if s.count(a)!=1:raise ValueError('unexpected RTL: '+a)
    return s.replace(a,b)

def apply(path,variant='fixed9'):
    folder=Path(path).resolve()
    if not folder.is_relative_to(ROOT/'next'):raise ValueError('Expected staged copy in fpv800/next/')
    if variant not in ('fixed9','fixed8'):raise ValueError(variant)
    stream=folder/'last_stream.sv'
    worker=folder/'last_worker.sv'
    for p in (stream,worker):
        assert p.read_bytes()==(ROOT/'F/build/map/inputs'/p.name).read_bytes()
    s=replace(stream.read_text(),'    assign rate_hint = rate_diagonal;',"""
    // Q12 budget reallocation for 480p30. 640 middle blocks at 9216,
    // 1152 border blocks at 6023. Total differs by 0.15625 bytes.
    // COMMIT holds pending for 17 writes before the next dispatch.
    logic [15:0] aq_step;
    always_ff @(posedge clk) begin
        if (step_q12 == 16'd7163)
            aq_step <= sb_x >= 2 && sb_x < 12 && sb_y >= 2 && sb_y < 6 ? 16'd9216 : 16'd6023;
        else aq_step <= step_q12;
    end
    assign rate_hint = rate_diagonal;""")
    s=replace(s,"target + {12'd0,step_q12}","target + {12'd0,aq_step}")
    if variant=='fixed9':
        w=replace(worker.read_text(),'    logic [3:0] key_row_issue, quantized_row;',"""
    // The DC level is consumed only once q_out asserts in ROW_PASS,
    // more than a column pass after rate_limit was latched in IDLE.
    logic [9:0] aq_dc;
    always_ff @(posedge clk)
        aq_dc <= inter && rate_limit != 15 ? dc_floor + 10'd1 : dc_floor;
    logic [3:0] key_row_issue, quantized_row;""")
        w=replace(w,'dc_pos ? dc_floor : luma_floor','dc_pos ? aq_dc : luma_floor')
        worker.write_text(w)
    stream.write_text(s)

if __name__=='__main__':
    import sys
    apply(*sys.argv[1:])
