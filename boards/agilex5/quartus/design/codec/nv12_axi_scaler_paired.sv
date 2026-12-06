// AXI4 single-ID, 256-bit master around the pitched scaler. All addresses are
// aligned to 32 bytes on AXI. Full read beats and masked write beats may include
// surrounding padding, so allocate DMA surfaces in rounded, isolated regions.
module nv12_axi_scaler_paired #(
    parameter int ADDR_BITS = 33
) (
    input  logic clk, rst, memory_ready,
    input  logic cmd_valid,
    output logic cmd_ready,
    input  logic [15:0] cmd_width, cmd_height,
    input  logic [ADDR_BITS-1:0] src_y, src_uv, dst_y, dst_uv,
    input  logic [31:0] src_y_pitch, src_uv_pitch, dst_y_pitch, dst_uv_pitch,
    output logic done_valid, done_error,
    input  logic done_ready,
    output logic recovery_required,

    output logic arvalid,
    input  logic arready,
    output logic [ADDR_BITS-1:0] araddr,
    input  logic rvalid, rlast,
    output logic rready,
    input  logic [1:0] rresp,
    input  logic [255:0] rdata,

    output logic awvalid,
    input  logic awready,
    output logic [ADDR_BITS-1:0] awaddr,
    output logic wvalid,
    input  logic wready,
    output logic [255:0] wdata,
    output logic [31:0] wstrb,
    input  logic bvalid,
    output logic bready,
    input  logic [1:0] bresp,

    output logic reads_drained,
    output logic [63:0] read_beats, write_beats
);
    // The wrapper exports the varying AXI signals. Tie AxLEN=0, AxSIZE=5,
    // AxBURST=INCR, AxID=0, AxLOCK=0 and WLAST=1 in the interconnect.
    localparam int TAG_BITS = ADDR_BITS-6;
    logic launch, core_ready, core_done, core_error, core_release;
    logic req_valid, req_ready, req_uv, req_last;
    logic [ADDR_BITS-1:0] req_top, req_bottom, req_dst;
    logic pair_valid, pair_ready, pair_uv, pair_last;
    logic [ADDR_BITS-1:0] pair_dst;
    logic [31:0] pair_top, pair_bottom;
    logic wr_valid, wr_ready;
    logic [ADDR_BITS-1:0] wr_addr;
    logic [15:0] wr_data;
    logic read_fault, write_fault, reported_fault, writes_drained;
    logic busy, calibration_lost;
    assign recovery_required = read_fault || write_fault || calibration_lost;
    assign cmd_ready = core_ready && memory_ready && !recovery_required;
    assign launch = cmd_valid && cmd_ready;
    assign done_error = recovery_required || core_error;
    // A fault may discard pixels in the local write combiner. It still owes
    // any already offered AW/W transaction and every accepted read response.
    assign done_valid = !rst && reads_drained && (recovery_required ?
                        !reported_fault && !awvalid && !wvalid && !bready : core_done && writes_drained);
    assign core_release = done_ready && done_valid && !recovery_required;
    // memory_ready is the synchronized conjunction of controller readiness
    // and successful calibration, as qualified by the EMIF shell.
    always_ff @(posedge clk) begin
        if (rst) begin
            busy <= 0;
            calibration_lost <= 0;
        end else begin
            if (launch) busy <= 1;
            if (core_release) busy <= 0;
            if (busy && !memory_ready && !done_valid) calibration_lost <= 1;
        end
    end
    always_ff @(posedge clk) begin
        if (rst)
            reported_fault <= 0;
        else if (recovery_required && done_valid && done_ready)
            reported_fault <= 1;
    end

    nv12_down2 #(.ADDR_BITS(ADDR_BITS)) core (
        .clk, .rst, .cmd_valid(launch), .cmd_ready(core_ready), .cmd_width, .cmd_height,
        .src_y, .src_uv, .dst_y, .dst_uv, .src_y_pitch, .src_uv_pitch, .dst_y_pitch, .dst_uv_pitch,
        .req_valid, .req_ready, .req_top, .req_bottom, .req_dst, .req_uv, .req_last,
        .pair_valid, .pair_ready, .pair_top, .pair_bottom, .pair_dst, .pair_uv, .pair_last,
        .wr_valid, .wr_ready, .wr_addr, .wr_data,
        .done_valid(core_done), .done_error(core_error), .done_ready(core_release)
    );

    // Two 32-byte slots per source row support unaligned four-byte reads.
    // Direct indexing by word bit 0 keeps both halves of a crossing resident.
    logic [1:0][1:0] valid;
    logic [TAG_BITS-1:0] tag[2][2];
    logic [TAG_BITS-1:0] even_predecessor_tag[2];
    logic [255:0] line[2][2];
    logic [ADDR_BITS-1:0] start_addr[2];
    logic [ADDR_BITS-1:5] needed_line[4];
    logic [3:0] miss, scheduled, candidates;
    logic [1:0] selected;
    logic offer_valid, offer_row;
    logic [ADDR_BITS-5:0] fill_entry[2];
    logic fill_read, fill_write;
    logic [1:0] pending_reads;
    wire [1:0] reserved_reads = pending_reads + 2'(offer_valid);
    wire ar_fire = arvalid && arready;
    wire r_fire = rvalid && rready;
    wire read_end = r_fire && rlast;
    wire malformed_return = r_fire && (rresp != 0 || !rlast);
    wire offer_next = req_valid && memory_ready && !recovery_required && !malformed_return &&
                      candidates != 0 && (!offer_valid || ar_fire) &&
                      (reserved_reads < 2 || read_end);
    wire [ADDR_BITS-6:0] fill_line = fill_entry[fill_read][ADDR_BITS-6:0];
    wire fill_row = fill_entry[fill_read][ADDR_BITS-5];

    assign start_addr[0] = req_top;
    assign start_addr[1] = req_bottom;
    for (genvar row=0; row<2; row++) begin : request_tags
        wire slot = start_addr[row][5];
        wire crosses_line = start_addr[row][4:0] >= 5'd29;
        wire [TAG_BITS-1:0] start_tag = start_addr[row][ADDR_BITS-1:6];
        wire [TAG_BITS-1:0] next_line_start_tag = slot ? even_predecessor_tag[row] : tag[row][1];
        assign needed_line[2*row] = start_addr[row][ADDR_BITS-1:5];
        assign needed_line[2*row+1] = start_addr[row][ADDR_BITS-1:5] + 1'b1;
        assign miss[2*row] = !valid[row][slot] || tag[row][slot] != start_tag;
        // The even successor of an odd line uses the next tag. Store its
        // predecessor on fill so comparing a crossing never adds to req_*.
        assign miss[2*row+1] = crosses_line && (!valid[row][!slot] || next_line_start_tag != start_tag);
    end
    assign candidates = miss & ~scheduled;
    always_comb begin
        if (candidates[0]) selected = 0;
        else if (candidates[2]) selected = 2;
        else if (candidates[1]) selected = 1;
        else selected = 3;
    end
    function automatic logic [31:0] load4(input logic row, input logic [ADDR_BITS-1:0] address);
        logic [511:0] pair;
        pair = {line[row][!address[5]], line[row][address[5]]};
        return pair[{1'b0,address[4:0],3'b000} +: 32];
    endfunction
    assign reads_drained = pending_reads==0 && !offer_valid;
    assign req_ready = reads_drained && !rst && !recovery_required && miss==0 && (!pair_valid || pair_ready);
    assign arvalid = !rst && offer_valid;
    assign rready = !rst && pending_reads!=0;
    always_ff @(posedge clk) begin
        if (rst) begin
            valid <= '0;
            scheduled <= '0;
            pair_valid <= 0;
            offer_valid <= 0;
            fill_read <= 0;
            fill_write <= 0;
            pending_reads <= 0;
            read_fault <= 0;
            read_beats <= 0;
        end else begin
            if (launch) begin
                valid <= '0;
                scheduled <= '0;
            end
            if (pair_ready)
                pair_valid <= 0;
            if (req_valid && req_ready) begin
                scheduled <= '0;
                pair_top <= load4(0,req_top);
                pair_bottom <= load4(1,req_bottom);
                pair_dst <= req_dst;
                pair_uv <= req_uv;
                pair_last <= req_last;
                pair_valid <= 1;
            end

            // Reserve a destination ahead of AR. Once visible, an offer must
            // survive stalls and a reported fault until the bus accepts it.
            if (ar_fire) begin
                fill_entry[fill_write] <= {offer_row,araddr[ADDR_BITS-1:5]};
                fill_write <= !fill_write;
                offer_valid <= 0;
            end
            if (offer_next) begin
                araddr <= {needed_line[selected],5'b0};
                offer_row <= selected[1];
                scheduled[selected] <= 1;
                offer_valid <= 1;
            end

            // Same-ID AXI responses are ordered. RLAST retires one destination
            // even after an error. A malformed non-final beat stops new offers
            // and leaves both the bad tail and any following request to drain.
            if (r_fire)
                read_beats <= read_beats + 1'b1;
            if (malformed_return)
                read_fault <= 1;
            if (read_end) begin
                fill_read <= !fill_read;
                if (!recovery_required && !malformed_return) begin
                    line[fill_row][fill_line[0]] <= rdata;
                    tag[fill_row][fill_line[0]] <= fill_line[ADDR_BITS-6:1];
                    valid[fill_row][fill_line[0]] <= 1;
                    if (!fill_line[0])
                        even_predecessor_tag[fill_row] <= fill_line[ADDR_BITS-6:1] - 1'b1;
                end
            end
            case ({ar_fire,read_end})
                2'b10: pending_reads <= pending_reads + 1'b1;
                2'b01: pending_reads <= pending_reads - 1'b1;
                default: ;
            endcase
        end
    end

    typedef enum logic [1:0] {COLLECT, ISSUE_AW_W, WAIT_B} write_state;
    write_state ws;
    logic spill, aw_sent, w_sent;
    logic [ADDR_BITS-1:5] write_line, spill_line;
    logic [7:0] spill_byte;
    logic [31:0] mask;
    logic [255:0] words;
    wire [4:0] lane = wr_addr[4:0];
    wire [ADDR_BITS-1:5] requested_line = wr_addr[ADDR_BITS-1:5];
    assign awvalid = !rst && ws==ISSUE_AW_W && !aw_sent;
    assign wvalid = !rst && ws==ISSUE_AW_W && !w_sent;
    assign awaddr = {write_line,5'b0};
    assign wdata = words;
    assign wstrb = mask;
    assign bready = !rst && ws==WAIT_B;
    assign wr_ready = !rst && !recovery_required && ws==COLLECT && !spill &&
                      (mask==0 || write_line==requested_line);
    assign writes_drained = ws==COLLECT && mask==0 && !spill;
    always_ff @(posedge clk) begin
        if (rst) begin
            ws <= COLLECT;
            mask <= '0;
            spill <= 0;
            write_fault <= 0;
            write_beats <= 0;
        end else begin
            case (ws)
                COLLECT: if (!recovery_required) begin
                    if (mask!=0 && (spill || core_done || (wr_valid && requested_line!=write_line))) begin
                        aw_sent <= 0;
                        w_sent <= 0;
                        ws <= ISSUE_AW_W;
                    end else if (spill) begin
                        write_line <= spill_line;
                        words[7:0] <= spill_byte;
                        mask[0] <= 1;
                        spill <= 0;
                    end else if (wr_valid && wr_ready) begin
                        write_line <= requested_line;
                        mask[lane] <= 1;
                        words[{lane,3'b000} +: 8] <= wr_data[7:0];
                        if (lane==31) begin
                            spill <= 1;
                            spill_byte <= wr_data[15:8];
                            spill_line <= requested_line + 1'b1;
                        end else begin
                            mask[lane+5'd1] <= 1;
                            words[{lane+5'd1,3'b000} +: 8] <= wr_data[15:8];
                        end
                    end
                end
                ISSUE_AW_W: begin
                    if (awready) aw_sent <= 1;
                    if (wready) w_sent <= 1;
                    if ((aw_sent || awready) && (w_sent || wready)) ws <= WAIT_B;
                end
                WAIT_B: if (bvalid) begin
                    write_beats <= write_beats + 1'b1;
                    if (bresp!=0) write_fault <= 1;
                    mask <= '0;
                    ws <= COLLECT;
                end
                default: ws <= COLLECT;
            endcase
        end
    end
endmodule
