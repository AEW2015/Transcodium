"""Assemble the search from the approved aligned_sad and the two new sections."""
from stage import ROOT,HERE,one
src=(ROOT/'F/build/map/inputs/aligned_sad.sv').read_text()
src=src[:src.index('// Standalone')] + '// Sol motion cost, with zero-code compatibility.\n' + src[src.index('// Source arrives'):]
src=one(src,'    input logic [7:0] min_gain_per_sample,','''    input logic [7:0] min_gain_per_sample,
    input logic [3:0] cost_code, rate_hint,
    input logic [5:0] x, y, cols,''')
src=one(src,'    wire [15:0] saved = baseline_sad - best_sad;', (HERE/'cost.svh').read_text())
src=one(src,'saved>=threshold ? winner','meets_gain ? winner')
src=one(src,'saved>=threshold ? best_sad','meets_gain ? winner_sad')
src=one(src,'running <= subtotal;', 'running <= subtotal; running_cost <= subtotal_cost;')
src=one(src,'''if (ret_id==0 || (mask[ret_id] && subtotal<best_sad)) begin
                        winner <= ret_id; best_sad <= subtotal;''','''if (ret_id==0 || (mask[ret_id] && subtotal<best_sad)) best_sad <= subtotal;
                    if (ret_id==0 || (mask[ret_id] && subtotal_cost<best_cost)) begin
                        winner <= ret_id; best_cost <= subtotal_cost; winner_sad <= subtotal;''')
(HERE/'aligned_sad.sv').write_text(src+'\n'+(HERE/'shadow.sv').read_text())
