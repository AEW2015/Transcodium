"""Stage one tested 854x480p30 padding-aware budget in a private F/H mix copy."""
from hashlib import sha256
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[2]
EXPECTED='678972be74de1cdec4d592364ed9f2e1510d6773c35899e6eb5d36944531dc38'
# center, outer, padded (Q12 bytes per 16x16), suppress padding residual.
MODES={
    0:(9216,6023,6023,False),
    1:(9216,6023,6023,True),
    2:(9216,6900,1024,True),
    3:(9830,6499,1024,True),
    4:(10560,6022,1024,True),
    5:(11264,5562,1024,True),
    6:(12288,4894,1024,True),
    7:(13312,4225,1024,True),
    8:(10560,5920,1024,True),
    9:(12288,4792,1024,True),
    10:(10560,6022,1024,False),
    11:(10240,6231,1024,True),
    12:(12288,4792,1600,True),
    13:(11264,5460,1024,True),
    14:(13312,4123,1024,True),
    15:(14336,3453,1024,True),
}
def replace(s,a,b):
    if s.count(a)!=1:raise ValueError(a)
    return s.replace(a,b)
def stage(path,mode=4):
    d=Path(path).resolve()
    if not d.is_relative_to(ROOT/'again'):raise ValueError('stage in a new private copy under fpv800/again')
    p=d/'last_stream.sv'
    if p.is_symlink() or sha256(p.read_bytes()).hexdigest()!=EXPECTED:raise ValueError('expected frozen F/H mix last_stream.sv')
    if mode=='sweep':
        # Test only, using four unused upper bits of the budget input.
        cfg='    wire [3:0] padding_policy = rate_tile_budget[19:16];'
        choices=MODES
    else:
        mode=int(mode);choices={mode:MODES[mode]}
        cfg=f"    localparam logic [3:0] padding_policy = 4'd{mode};"
    s=p.read_text()
    a=s.index('    logic [15:0] aq_step;')
    b=s.index('    assign rate_hint',a)
    body=cfg+"""
    // 896x512 coded, 854x480 visible. The partial column starting at
    // x=848 remains visible. Keep the original 640 center blocks.
    wire aq_center = sb_x >= 2 && sb_x < 12 && sb_y >= 2 && sb_y < 6;
    wire aq_padding = (sb_x == 13 && sub[2]) || (sb_y == 7 && sub[3]);
    wire aq_native = aq_mode == 15 && step_q12 == 16'd7163 &&
                     sb_x_last == 13 && sb_y_last == 7;
    logic [15:0] aq_step;
    logic omit_padding;
    always_ff @(posedge clk) begin
        // Compute the next increment during block setup. The registered
        // suppression bit affects transform retention only. Keep the actual
        // rate pressure in the motion path and preserve every coded record.
        omit_padding <= 0;
        if (aq_mode[3] && step_q12 == 16'd7163)
            aq_step <= aq_center ? 16'd9216 : 16'd6023;
        else aq_step <= step_q12;
        if (aq_native) begin
            case (padding_policy)
"""
    for num,(center,outer,pad,suppress) in choices.items():
        if center*640+outer*980+pad*172 > 9216*640+6023*1152:raise ValueError(num)
        body+=f"""                4'd{num}: begin
                    aq_step <= aq_padding ? 16'd{pad} : aq_center ? 16'd{center} : 16'd{outer};
                    omit_padding <= {"aq_padding" if suppress else "1'b0"};
                end
"""
    body+="""                default: ;
            endcase
        end
    end
    wire [3:0] retain_level = omit_padding ? 4'd15 : rate_diagonal;
"""
    s=s[:a]+body+s[b:]
    s=replace(s,'.inter(!byte_key), .rate_diagonal,','.inter(!byte_key), .rate_diagonal(retain_level),')
    if mode=='sweep':
        s=replace(s,'>= rate_tile_budget ?',">= {4'b0,rate_tile_budget[15:0]} ?")
    t=p.with_suffix('.pending')
    with t.open('x') as f:f.write(s)
    t.replace(p)
    print(sha256(s.encode()).hexdigest(),p)
if __name__=='__main__':stage(*sys.argv[1:])
