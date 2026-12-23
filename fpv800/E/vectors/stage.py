"""Fixed Q160 profile, AV1 single LAST, identity GLOBALMV and neighbor-predicted block vectors."""
from pathlib import Path
import re,shutil,sys
here=Path(__file__).resolve().parent
def sub(s,a,b):
    if s.count(a)!=1:raise ValueError(a)
    return s.replace(a,b)

def context(s):
    # AOM AV1 tables, section 9.3. Coordinates are always multiples of 16.
    # Repack the existing Q160 seeds into 0..374. The new entries then fit
    # before address 512. Active contexts remain in the top half of the RAM.
    old={int(i):int(h,16) for i,h in re.findall(r"words\[(\d+)\] = 51'h([0-9a-fA-F]+);",s)}
    def orig(i):
        c=i-int(i>10)
        return i if i==10 or i>=275 else 375+c if c<137 else 750+c
    seeds=[old[orig(i)] for i in range(375)]
    modes={}
    def add(addr,*levels):
        assert addr not in modes
        modes[addr]=len(seeds)
        a=[32768-x for x in levels]
        if len(a)==3:
            seeds.append(a[0]+(a[1]<<15)+(a[2]<<36))
        else:
            for j in range(0,len(a),2):
                seeds.append(a[j]+((a[j+1] if j+1<len(a) else 0)<<15))
    for code,t in enumerate([15339,12222,28622,19923,13104,24560],550):add(code,t)
    add(556,4096,11264,19328)
    for base in (560,568):
        add(base,16384)
        add(base+1,28672,30976,31858,32320,32551,32656,32740,32757,32762,32767)
        for i,x in enumerate([136,140,148,160]):add(base+2+i,128*x)
        add(base+6,8192,17408,21248)
    assert len(seeds)<512
    init=s.index('    initial begin')
    end=s.index('    typedef enum',init)
    s=s[:init]+'    initial begin\n'+''.join(f"        words[{k}] = 51'h{v:013x};\n" for k,v in enumerate(seeds))+'    end\n\n'+s[end:]
    s=sub(s,'            default: base_of', ''.join(f"            10'd{a}: base_of = 9'd{b};\n" for a,b in modes.items())+'            default: base_of')
    start=s.index('    // Coarse seed rows')
    end=s.index('    wire [50:0] write_word',start)
    s=s[:start]+'''    // This physical profile always selects the Q160 seed set.
`ifdef VERILATOR
    always_ff @(posedge clk) if(load && !coarse) $fatal(1,"Q160 only");
`endif
'''+s[end:]
    s=sub(s,'seed_address(load_address[8:0], coarse)',"{1'b0,load_address[8:0]}")
    s=sub(s,'in_address[9] && in_symbol < in_max_symbol ?',"""in_address[9] && in_max_symbol != 10 && in_symbol < in_max_symbol ?""")
    return s,len(seeds)-1

def apply(rtl):
    def patch(fname,changes):
        p=rtl/fname
        s=p.read_text()
        for a,b in changes:s=sub(s,a,b)
        p.write_text(s)
    bank=rtl/'av1_cdf_bank.sv'
    source,end=context(bank.read_text())
    bank.write_text(source)
    patch('av1_residual_tile.sv',[("CDF_ADDR'(374)",f"CDF_ADDR'({end})")])
    shutil.copyfile(here/'fpv_mv_syntax.sv',rtl/'fpv_mv_syntax.sv')
    if (rtl/'rtl.f').exists():
        patch('rtl.f',[('av1_fixed_tile.sv\n','fpv_mv_syntax.sv\nav1_fixed_tile.sv\n')])
    if (rtl/'ingress_pair.sv').exists():
        patch('ingress_pair.sv',[('    fpv_last lane (','    fpv_last lane (.selected,')])
    patch('fpv_last.sv',[('    input logic clk, reset, key, coarse,','    input logic [3:0] selected,\n    input logic clk, reset, key, coarse,'),
      ('    last_stream encoder (','    last_stream encoder (.selected,')])
    patch('last_stream.sv',[('    input logic key,','    input logic [3:0] selected,\n    input logic key,'),
       ('    wire syntax_skip;','''    wire syntax_skip;
    logic [3:0] mv_latch;
    wire [3:0] syntax_mv;
    always_ff @(posedge clk) if (rd_valid && rd_ready) mv_latch<=selected;'''),
       ('        .allow_skip(!byte_key),','        .mv_in(byte_key ? 4\'d0 : mv_latch), .mv_out(syntax_mv),\n        .allow_skip(!byte_key),'),
       ('        .block_skip(syntax_skip),',"""        .mv_in(syntax_mv),.cols({sb_x_last[3:0],2'b0}+6'd4),
        .block_skip(syntax_skip),""")])
    patch('av1_tile_coeff_queue.sv',[('    input logic allow_skip,','''    input logic [3:0] mv_in,
    output logic [3:0] mv_out,
    input logic allow_skip,'''),
      ('    logic [21:0] position [BLOCK_SLOTS];','''    logic [3:0] vectors [BLOCK_SLOTS];
    assign mv_out=vectors[head];
    logic [21:0] position [BLOCK_SLOTS];'''),
      ('                position[tail] <=','                vectors[tail] <= mv_in;\n                position[tail] <=')])
    patch('av1_fixed_tile.sv',[('    input logic block_valid, block_skip,','''    input logic [3:0] mv_in,
    input logic [5:0] cols,
    input logic block_valid, block_skip,'''),
      ('    wire mode_fire =','''    wire mv_valid,mv_last;
    wire [9:0] mv_addr;
    wire [3:0] mv_sym,mv_top;
    fpv_mv_syntax motion(
        .clk,.reset,.start(block_valid && block_ready && !key),
        .x(block_x[9:4]),.y(block_y[9:4]),.cols,.choice(mv_in),
        .ready(state==NEWMV && entropy_mode_ready), .valid(mv_valid),.last(mv_last),
        .addr(mv_addr),.sym(mv_sym),.top(mv_top));
    wire mode_fire ='''),
       ('''            NEWMV: begin mode_address = MODE_NEWMV + 10'(neighbors); mode_symbol = 1; end
            GLOBALMV: mode_address = MODE_GLOBALMV;''','''            NEWMV: begin
                mode_valid=mv_valid; mode_address=mv_addr; mode_symbol=mv_sym; mode_max=mv_top;
            end'''),
       ('''                NEWMV: if (mode_fire) state <= GLOBALMV;
                GLOBALMV: if (mode_fire) state <= skip_block ? SKIP_DONE : COEFF;''','''                NEWMV: if (mode_fire && mv_last) state <= skip_block ? SKIP_DONE : COEFF;''')])
    # Reserve ID[55:48] only for the F requester. The host tag echoes intact.
    patch('last_stream.sv',[('    input logic [3:0] selected,','    output wire [3:0] rate_hint,\n    input logic [3:0] selected,'),
         ('    logic [3:0] rate_diagonal;','    logic [3:0] rate_diagonal;\n    assign rate_hint = rate_diagonal;')])
    patch('fpv_last.sv',[('    input logic [3:0] selected,','    output wire [3:0] rate_hint,\n    input logic [3:0] selected,'),
         ('last_stream encoder (.selected,','last_stream encoder (.rate_hint,.selected,')])
    if (rtl/'ingress_pair.sv').exists():
        patch('ingress_pair.sv',[("wire motion_enable = 1'b1;", '''wire motion_enable = id[55:48] != 8'hff;
    wire [3:0] rate_hint;
    logic [7:0] gain;
    // Default 2. Codes 1..127 select 0..126. Bit 55 adds bit pressure.
    // Subsample at block launch inside aligned_sad, never during a search.
    always_ff @(posedge clk)
        gain <= (id[54:48]==0 ? 8'd2 : {1'b0,id[54:48]}-8'd1)
              + (id[55] ? {3'b0,rate_hint,1'b0} : 8'b0);'''),
         ('fpv_last lane (.selected,','fpv_last lane (.rate_hint,.selected,'),
         ("min_gain_per_sample(8'd2)","min_gain_per_sample(gain)")])
if __name__=='__main__':apply(Path(sys.argv[1]))
