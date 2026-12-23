"""Move AV1 command base decoding to the queue input stage in a private F/H copy."""
from pathlib import Path
from hashlib import sha256
import sys

ROOT=Path(__file__).resolve().parents[2]
ORIGINAL={
 'av1_residual_tile.sv':'130497aa863468e4e4ebed15449bff945978389b89aca50870d2f81cd6ece73a',
 'av1_adaptive_tile.sv':'269ad083ecf693e0516e11c66b13cb03b84cf5388330386e0cec280613d85093',
 'av1_cdf_bank.sv':'7b1c5d69b07025a885a148675858d50860af1a754a1a9e50185b82e14c97f0ab',
}
def one(s,a,b):
    if s.count(a)!=1:raise ValueError(a)
    return s.replace(a,b)

def stage(path):
    d=Path(path).resolve()
    if not d.is_relative_to(ROOT):raise ValueError('only a new staged copy under fpv800/next')
    src={}
    for name,h in ORIGINAL.items():
        p=d/name
        if p.is_symlink() or sha256(p.read_bytes()).hexdigest()!=h:raise ValueError(name)
        src[name]=p.read_text()
    tile,lane,bank=src.values()
    # Preserve arbitrary logical IDs and the canonical table verbatim.
    start=bank.index('    function automatic logic [8:0] base_of')
    stop=bank.index('    endfunction',start)+len('    endfunction\n')
    decode=bank[start:stop]
    bank=bank[:start]+bank[stop:]
    bank=one(bank,'    input logic in_valid,','    input logic [8:0] in_base,\n    input logic in_valid,')
    bank=one(bank,' : base_of(in_address);',' : in_base;')
    lane=one(lane,'    input logic in_valid,','    input logic [8:0] in_base,\n    input logic in_valid,')
    lane=one(lane,'        .in_address, .in_symbol,','        .in_base, .in_address, .in_symbol,')
    tile=one(tile,'    (* ram_style = "distributed" *) logic [18:0] commands [0:63];',
        decode+'''    // Keep the original credit and visibility pointers. A push reserves
    // its slot immediately and presents a registered logical ID to base_of.
    // One clock later the decoded address and complete command enter the
    // original 64-slot queue together. A 28-bit word fits one 36-bit EBR.
    (* ram_style="block", syn_ramstyle="block_ram" *) logic [27:0] commands [0:63];
    logic [18:0] pending;
    logic pending_valid;
    wire [27:0] expanded={base_of(pending[18:9]),pending};''')
    a=tile.index('    // An inferred synchronous RAM')
    b=tile.index('    assign start_ready',a)
    tile=tile[:a]+'''    // readable_wr marks the first command not yet committed to RAM.
    // Prefetch the next head on each actual dequeue, or retain the current
    // head through stalls. An arriving word at that head is forwarded on
    // the commit edge, suppressing the same-address synchronous read.
    logic [6:0] readable_wr;
    wire issue = enabled && rd != readable_wr;
    wire pop = issue && lane_ready;
    wire [6:0] successor = rd + 1'b1;
    wire [5:0] next_head = pop ? successor[5:0] : rd[5:0];
    wire read_head = pop ? successor != readable_wr : rd != readable_wr;
    wire write_pending = !reset && pending_valid && state == CODING;
    logic [27:0] from_ram, from_push;
    logic first_word;
    wire [27:0] command = first_word ? from_push : from_ram;
    always_ff @(posedge clk) begin
        if (push)
            pending <= {address, using_mode ? mode_symbol : token_symbol,
                        using_mode ? mode_max : token_max, using_mode || token_kind != 3'd7};
        if (write_pending) commands[readable_wr[5:0]] <= expanded;
        if (read_head) from_ram <= commands[next_head];
        from_push <= expanded;
        first_word <= !read_head;
    end
''' +tile[b:]
    a=tile.index('            readable_wr <= 0;')
    b=tile.index('        end\n    end\n\n    av1_adaptive_tile',a)
    tile=tile[:a]+'''            readable_wr <= 0;
            pending_valid <= 0;
        end else begin
            pending_valid <= push;
            readable_wr <= wr;
            if (push) wr <= wr + 1'b1;
            if (pop) rd <= successor;
''' +tile[b:]
    tile=one(tile,'        .in_address(command[18:9]),','        .in_base(command[27:19]), .in_address(command[18:9]),')
    for name,s in zip(src,[tile,lane,bank],strict=True):
        p=d/name
        # Replace, do not mutate a possible hard link to the original tree.
        t=p.with_suffix('.pending')
        with t.open('x') as f:f.write(s)
        t.replace(p)
        print(sha256(s.encode()).hexdigest(),name)
if __name__=='__main__':stage(sys.argv[1])
