`timescale 1ns/1ps
// Two simultaneous 32-bit ports. Addresses 0..5119 store two vectors
// per word. Addresses 6144..16383 store one 25-bit score per word.
// Read both halves of a four-vector page for associative reloads.
// During pricing only the selected vector pair and selected cost matter.
module dictionary13(
    input wire clk,
    input wire [8:0] cell_id,
    input wire insert,
    input wire [4:0] insert_id,
    input wire [13:0] motion,
    input wire priced,
    input wire [4:0] price_id,
    input wire [24:0] cost,
    input wire save_size,
    input wire [5:0] size,
    input wire [2:0] line,
    output wire [55:0] page,
    output logic [5:0] length,
    input wire rd_en,
    input wire [8:0] rd_cell,
    input wire [4:0] rd_id,
    output wire [13:0] rd_motion,
    output wire [24:0] rd_cost,
    output wire [5:0] rd_size
);
    wire [8:0] idx=rd_en?rd_cell:cell_id;
    wire [3:0] pair_id=insert?insert_id[4:1]:rd_en?rd_id[4:1]:{line,1'b0};
    wire [13:0] aa={1'b0,idx,pair_id};
    wire [13:0] ab=(insert||priced||rd_en)?{idx+9'd192,priced?price_id:rd_id}:{1'b0,idx,line,1'b1};
    wire [31:0] va={2{2'b0,motion}};
    wire [31:0] vb={7'd0,cost};
    wire [3:0] mask_n=insert_id[0]?4'b0011:4'b1100;
    wire [31:0] qa,qb;
    logic select_high;
    (* syn_ramstyle="block_ram" *) logic [5:0] lengths[0:319];
    always_ff @(posedge clk)begin
        if(save_size)lengths[cell_id]<=size;
        length<=lengths[idx];
        select_high<=rd_id[0];
    end
`ifdef CENTER_DP13
    DPSC512K #(.OUTREG_A("NO_REG"),.OUTREG_B("NO_REG"),.GSR("DISABLED"),
        .ECC_BYTE_SEL("BYTE_EN")) dictionary(
        .CLK(clk),.CEOUTA(1'b1),.CEOUTB(1'b1),
        .CEA(1'b1),.CSA(1'b1),.WEA(insert),.ADA(aa),.BENA_N(insert?mask_n:4'b0),
        .RSTA(1'b0),.DIA(va),.DOA(qa),
        .CEB(1'b1),.CSB(1'b1),.WEB(priced),.ADB(ab),.BENB_N(4'b0),
        .RSTB(1'b0),.DIB(vb),.DOB(qb));
`else
    logic [31:0] mem[0:16383],lo,hi;
    always_ff @(posedge clk)begin
        if(insert)begin
            if(!mask_n[0])mem[aa][15:0]<=va[15:0];
            if(!mask_n[2])mem[aa][31:16]<=va[31:16];
        end else lo<=mem[aa];
        if(priced)mem[ab]<=vb;
        else hi<=mem[ab];
    end
    assign qa=lo;
    assign qb=hi;
`endif
    assign page={qb[29:16],qb[13:0],qa[29:16],qa[13:0]};
    assign rd_motion=select_high?qa[29:16]:qa[13:0];
    assign rd_cost=qb[24:0];
    assign rd_size=length;
`ifndef SYNTHESIS
    always_ff @(posedge clk)begin
        if(insert||priced||rd_en)begin
            assert(!rd_en||!(insert||priced));
            assert(idx<320&&aa<5120&&aa!=ab);
            if(priced||rd_en)assert(ab>=6144);
        end
    end
`endif
endmodule
