// AXI4 single-ID, 256-bit master around the pitched scaler. All addresses are
// aligned to 32 bytes on AXI. Full read beats and masked write beats may include
// surrounding padding, so allocate DMA surfaces in rounded, isolated regions.
module p4v2_nv12_axi_scaler #(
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
    assign done_valid = !rst && (recovery_required ? !reported_fault : core_done && writes_drained);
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
        else if (recovery_required && done_ready)
            reported_fault <= 1;
    end

    p4v2_nv12_down2 #(.ADDR_BITS(ADDR_BITS)) core (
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
    logic [255:0] line[2][2];
    logic [ADDR_BITS-1:0] start_addr[2], needs[4];
    logic [3:0] miss;
    logic [1:0] selected;
    logic fill_row;
    typedef enum logic [1:0] {LOOKUP, ISSUE_AR, FILL} read_state;
    read_state rs;
    assign start_addr[0] = req_top;
    assign start_addr[1] = req_bottom;
    for (genvar row=0; row<2; row++) begin : request_tags
        assign needs[2*row] = start_addr[row];
        assign needs[2*row+1] = start_addr[row]+3;
        for (genvar offset=0; offset<2; offset++) begin : check_tag
            localparam int N=2*row+offset;
            wire slot=needs[N][5];
            assign miss[N] = !valid[row][slot] || tag[row][slot] != needs[N][ADDR_BITS-1:6];
        end
    end
    always_comb begin
        if (miss[0]) selected = 0;
        else if (miss[1]) selected = 1;
        else if (miss[2]) selected = 2;
        else selected = 3;
    end
    function automatic logic [31:0] load4(input logic row, input logic [ADDR_BITS-1:0] address);
        logic [511:0] pair;
        pair = {line[row][!address[5]], line[row][address[5]]};
        return pair[{1'b0,address[4:0],3'b000} +: 32];
    endfunction
    assign req_ready = rs==LOOKUP && !rst && !recovery_required && miss==0 && (!pair_valid || pair_ready);
    assign arvalid = !rst && rs==ISSUE_AR;
    assign rready = !rst && rs==FILL;
    always_ff @(posedge clk) begin
        if (rst) begin
            valid <= '0;
            pair_valid <= 0;
            rs <= LOOKUP;
            read_fault <= 0;
            read_beats <= 0;
        end else begin
            if (launch)
                valid <= '0;
            if (pair_ready)
                pair_valid <= 0;
            case (rs)
                LOOKUP: if (req_valid && !recovery_required) begin
                    if (miss!=0) begin
                        araddr <= {needs[selected][ADDR_BITS-1:5],5'b0};
                        fill_row <= selected[1];
                        rs <= ISSUE_AR;
                    end else if (req_ready) begin
                        pair_top <= load4(0,req_top);
                        pair_bottom <= load4(1,req_bottom);
                        pair_dst <= req_dst;
                        pair_last <= req_last;
                        pair_uv <= req_uv;
                        pair_valid <= 1;
                    end
                end
                ISSUE_AR: if (arready) rs <= FILL;
                FILL: if (rvalid) begin
                    read_beats <= read_beats + 1'b1;
                    if (rresp != 0 || !rlast) begin
                        read_fault <= 1;
                    end else begin
                        line[fill_row][araddr[5]] <= rdata;
                        tag[fill_row][araddr[5]] <= araddr[ADDR_BITS-1:6];
                        valid[fill_row][araddr[5]] <= 1;
                    end
                    rs <= LOOKUP;
                end
                default: rs <= LOOKUP;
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
