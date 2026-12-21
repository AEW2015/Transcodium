// 128-byte aligned fills for the fixed UHD source. Each of the two logical
// rows reserves one cache group and one in-order AXI burst.
module p4v2_prores_scale_read_burst4 #(parameter int ADDR_BITS=33) (
    input logic clk, rst, launch, launch_legal, memory_ready, recovery_required,
    input logic req_valid, req_uv, req_last,
    input logic [ADDR_BITS-1:0] req_top, req_bottom, req_dst,
    output logic req_ready,
    output logic pair_valid, pair_uv, pair_last,
    output logic [ADDR_BITS-1:0] pair_dst,
    output logic [31:0] pair_top, pair_bottom,
    input logic pair_ready,
    output logic arvalid,
    output logic [ADDR_BITS-1:0] araddr,
    output logic [7:0] arlen,
    input logic arready,
    output logic rready,
    input logic rvalid, rlast,
    input logic [1:0] rresp,
    input logic [255:0] rdata,
    output logic reads_drained, read_fault,
    output logic [63:0] read_beats
);
    typedef logic [ADDR_BITS-1:7] group_t;
    typedef struct packed {logic row; group_t group_addr;} fill_t;
    logic [1:0] valid, scheduled;
    group_t stored_group[2];
    logic [255:0] cache[2][4];
    logic [1:0] miss, candidates, pending_reads, fill_beat;
    logic bad_return, take_ar, take_r, end_r, can_offer;
    logic offer, offer_row, select_row, fill_read, fill_write;
    fill_t fills[2], incoming;
    group_t current_group[2];

    assign current_group[0]=req_top[ADDR_BITS-1:7];
    assign current_group[1]=req_bottom[ADDR_BITS-1:7];
    for (genvar row=0; row<2; row++) begin : groups
        assign miss[row]=!valid[row] || stored_group[row]!=current_group[row];
    end
    assign candidates=miss & ~scheduled;
    assign select_row=!candidates[0];
    assign incoming=fills[fill_read];

    assign arvalid=!rst && offer;
    assign arlen=8'd3;
    assign rready=!rst && pending_reads!=0;
    assign take_ar=arvalid && arready;
    assign take_r=rvalid && rready;
    assign end_r=take_r && rlast;
    assign bad_return=take_r && (rresp!=0 || rlast!=(fill_beat==3));
    assign can_offer=req_valid && memory_ready && !recovery_required && !bad_return &&
                     candidates!=0 && (!offer || take_ar) &&
                     (pending_reads+2'(offer)<2 || end_r);
    assign reads_drained=pending_reads==0 && !offer;
    assign req_ready=!rst && !recovery_required && reads_drained && miss==0 && (!pair_valid || pair_ready);

    always_ff @(posedge clk) begin
        if (rst) begin
            valid<=0;
            scheduled<=0;
            pair_valid<=0;
            offer<=0;
            fill_read<=0;
            fill_write<=0;
            pending_reads<=0;
            fill_beat<=0;
            read_fault<=0;
            read_beats<=0;
        end else begin
            if (launch) begin
                valid<=0;
                scheduled<=0;
                if (!launch_legal) read_fault<=1;
            end
            if (pair_ready) pair_valid<=0;
            if (req_valid && req_ready) begin
                scheduled<=0;
                pair_valid<=1;
                pair_uv<=req_uv;
                pair_last<=req_last;
                pair_dst<=req_dst;
                pair_top<=cache[0][req_top[6:5]][{req_top[4:2],5'd0}+:32];
                pair_bottom<=cache[1][req_bottom[6:5]][{req_bottom[4:2],5'd0}+:32];
            end
            if (take_ar) begin
                fills[fill_write]<={offer_row,araddr[ADDR_BITS-1:7]};
                fill_write<=!fill_write;
                offer<=0;
            end
            if (can_offer) begin
                araddr<={current_group[select_row],7'd0};
                offer_row<=select_row;
                scheduled[select_row]<=1;
                valid[select_row]<=0;
                offer<=1;
            end
            if (take_r) begin
                read_beats<=read_beats+1'b1;
                fill_beat<=rlast ? 2'd0 : fill_beat+1'b1;
                if (bad_return) read_fault<=1;
                if (!recovery_required && !bad_return) begin
                    cache[incoming.row][fill_beat]<=rdata;
                    if (rlast) begin
                        stored_group[incoming.row]<=incoming.group_addr;
                        valid[incoming.row]<=1;
                    end
                end
                if (rlast) fill_read<=!fill_read;
            end
            case ({take_ar,end_r})
                2'b10: pending_reads<=pending_reads+1'b1;
                2'b01: pending_reads<=pending_reads-1'b1;
                default: ;
            endcase
        end
    end
endmodule
