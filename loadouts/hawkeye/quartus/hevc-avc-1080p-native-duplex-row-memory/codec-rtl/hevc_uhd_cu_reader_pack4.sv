// Two coding-unit buffers over one fenced, immutable UHD I420 surface.
// Bank ownership changes after exactly 96 ordered reads or 192 sample words.
module hevc_uhd_cu_reader_pack4 #(
    parameter int READ_WINDOW = 24
) (
    input logic clk, reset,
    input logic cmd_valid,
    output logic cmd_ready,
    input logic [32:0] luma_base, chroma_base,
    output logic arvalid,
    input logic arready,
    output logic [32:0] araddr,
    input logic rvalid,
    output logic rready,
    input logic rlast,
    input logic [1:0] rresp,
    input logic [255:0] rdata,
    output logic sample_valid,
    input logic sample_ready,
    output logic [31:0] sample_data,
    output logic sample_last,
    output logic done_valid,
    input logic done_ready,
    output logic [21:0] done_bytes,
    output logic [7:0] done_status
);
    typedef enum logic [1:0] {IDLE, RUN, REPORT} state_t;
    state_t state;
    logic [32:0] saved_base, plane_base;
    logic fetching, emitting, fetch_bank, emit_bank, all_fetched;
    logic [1:0] bank_ready, bank_last;
    logic [6:0] offered, retired, offered_next, retired_next;
    logic failed, address_held, issue, receive, retire, bad_reply;
    logic [5:0] column;
    logic [6:0] band;
    logic [8:0] sample_index;
    logic second_unit, chroma;
    logic [10:0] hd_row, visible_row;
    logic [11:0] uhd_row;
    logic [4:0] emit_lane;
    logic [255:0] row_top, row_bottom;
    logic [4:0] row_lane;
    logic row_valid, row_pair_last, row_frame_last, row_capture, sample_fire;

    initial if (READ_WINDOW < 1 || READ_WINDOW > 96)
        $error("READ_WINDOW must fit the 96-line UHD coding-unit pair");

    assign cmd_ready = !reset && state == IDLE;
    assign arvalid = !reset && state == RUN && fetching && offered < 96 &&
                     (address_held || (!failed && offered - retired < 7'(READ_WINDOW)));
    assign rready = !reset && state == RUN && fetching && retired < offered;
    assign issue = arvalid && arready;
    assign receive = rvalid && rready;
    assign retire = receive && rlast;
    assign bad_reply = receive && (!rlast || rresp != 0);
    assign offered_next = offered + 7'(issue);
    assign retired_next = retired + 7'(retire);
    assign sample_valid = !reset && state == RUN && row_valid;
    assign sample_last = sample_valid && row_frame_last;
    assign sample_fire = sample_valid && sample_ready;
    assign row_capture = !reset && state == RUN && emitting && !(row_valid && row_pair_last) &&
                         (!row_valid || sample_ready);
    assign done_valid = !reset && state == REPORT;

    assign chroma = offered[6];
    assign hd_row = chroma ? {1'b0, band, offered[3:1]} : {band, offered[5:2]};
    assign visible_row = chroma ? (hd_row > 539 ? 11'd539 : hd_row) : (hd_row > 1079 ? 11'd1079 : hd_row);
    assign uhd_row = {visible_row, chroma ? offered[0] : offered[1]};
    assign plane_base = !chroma ? saved_base : saved_base + (offered[4] ? 33'd10368000 : 33'd8294400);
    assign araddr = chroma ? plane_base + 33'(uhd_row) * 33'd1920 + {22'd0, column, 5'd0} :
                             plane_base + 33'(uhd_row) * 33'd3840 + {21'd0, column, offered[0], 5'd0};

    assign emit_lane = sample_index[8] ? {second_unit, sample_index[2:0], 1'b0} : {sample_index[3:0], 1'b0};

    // Luma return index bit 1 and chroma index bit 0 select the
    // top/bottom members of a pair. The rest select one of 48 rows.
    // The high bit reserves separate write and read slots while the
    // fetch and emit sides run concurrently.
    wire line_write = retire && !failed && !bad_reply;
    wire write_bottom = retired[6] ? retired[0] : retired[1];
    wire [5:0] write_row = retired[6] ? {2'b10, retired[4:1]} : {1'b0, retired[5:2], retired[0]};
    wire [5:0] read_row = sample_index[8] ? {2'b10, sample_index[6:3]} :
                                           {1'b0, sample_index[7:4], second_unit};
    wire [6:0] write_address = {fetch_bank, write_row};
    wire [6:0] read_address = {emit_bank, read_row};
    logic pending_valid, pending_bottom;
    logic [6:0] pending_address;
    logic [255:0] pending_data;

    // Save the accepted return before the RAM write-enable fanout.
    // Its final write commits at least one edge before the first read.
    always_ff @(posedge clk) begin
        if (reset) pending_valid <= 0;
        else pending_valid <= line_write;
        if (line_write) begin
            pending_bottom <= write_bottom;
            pending_address <= write_address;
            pending_data <= rdata;
        end
    end

    // Each stripe has one synchronous write and one synchronous read.
    // The capture edge is unchanged and read data holds under stalls.
    for (genvar side = 0; side < 2; side++) begin : paired_rows
        for (genvar stripe = 0; stripe < 8; stripe++) begin : stripes
            (* ramstyle = "M20K, no_rw_check" *) logic [31:0] rows [0:127];
            logic [31:0] row_word;
            always_ff @(posedge clk)
                if (!reset && pending_valid && pending_bottom == (side == 1))
                    rows[pending_address] <= pending_data[32*stripe+:32];
            always_ff @(posedge clk)
                if (row_capture) row_word <= rows[read_address];
            if (side == 0)
                assign row_top[32*stripe+:32] = row_word;
            else
                assign row_bottom[32*stripe+:32] = row_word;
        end
    end

`ifndef SYNTHESIS
    always_ff @(posedge clk) if (!reset) begin
        if (line_write) begin
            assert (write_row < 48 && !bank_ready[fetch_bank])
                else $fatal(1, "write escaped the reserved fetch bank");
        end
        if (row_capture) begin
            assert (read_row < 48 && bank_ready[emit_bank])
                else $fatal(1, "read escaped the published emit bank");
        end
        if (pending_valid && row_capture) begin
            assert (pending_address[6] != emit_bank)
                else $fatal(1, "attempted a same-slot synchronous RAM collision");
        end
    end
`endif

    always_ff @(posedge clk) if (row_capture) begin
        row_lane <= emit_lane;
        row_pair_last <= second_unit && sample_index == 380;
        row_frame_last <= bank_last[emit_bank] && second_unit && sample_index == 380;
    end
    for (genvar lane = 0; lane < 4; lane++) begin : downsample
        logic [4:0] offset;
        logic [8:0] top_pair, bottom_pair;
        logic [9:0] rounded_sum;
        assign offset = row_lane + 5'(2 * lane);
        assign top_pair = 9'(row_top[{offset, 3'd0}+:8]) + 9'(row_top[{offset, 3'd0}+8+:8]);
        assign bottom_pair = 9'(row_bottom[{offset, 3'd0}+:8]) + 9'(row_bottom[{offset, 3'd0}+8+:8]);
        assign rounded_sum = 10'(top_pair) + 10'(bottom_pair) + 10'd2;
        assign sample_data[8*lane+:8] = rounded_sum[9:2];
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            address_held <= 0;
            row_valid <= 0;
        end else begin
            address_held <= arvalid && !arready;
            if (row_capture || sample_fire) row_valid <= row_capture;
            case (state)
                IDLE: if (cmd_valid) begin
                    saved_base <= luma_base;
                    column <= 0;
                    band <= 0;
                    done_bytes <= 0;
                    failed <= 0;
                    fetching <= 0;
                    emitting <= 0;
                    fetch_bank <= 0;
                    emit_bank <= 0;
                    all_fetched <= 0;
                    bank_ready <= 0;
                    if (luma_base[4:0] == 0 && chroma_base == luma_base + 33'd8294400 &&
                        {1'b0, luma_base} + 34'd12441600 <= (34'd1 << 33)) begin
                        done_status <= 0;
                        state <= RUN;
                    end else begin
                        done_status <= 1;
                        state <= REPORT;
                    end
                end
                RUN: begin
                    if (fetching) begin
                        offered <= offered_next;
                        retired <= retired_next;
                        if (bad_reply) begin
                            failed <= 1;
                            done_status <= 2;
                        end
                        if (failed || bad_reply) begin
                            if (offered_next == retired_next && !(arvalid && !arready)) fetching <= 0;
                        end else if (retired_next == 96) begin
                            fetching <= 0;
                            bank_ready[fetch_bank] <= 1;
                            bank_last[fetch_bank] <= band == 67 && column == 59;
                            fetch_bank <= !fetch_bank;
                            if (column < 59) column <= column + 1'b1;
                            else if (band < 67) begin
                                column <= 0;
                                band <= band + 1'b1;
                            end else all_fetched <= 1;
                        end
                    end else if (!failed && !all_fetched && !bank_ready[fetch_bank]) begin
                        offered <= 0;
                        retired <= 0;
                        fetching <= 1;
                    end

                    // Once a ready bank exposes valid samples, drain it even
                    // if the concurrent next bank encounters a bad response.
                    if (row_capture) begin
                        if (sample_index != 380) sample_index <= sample_index + 9'd4;
                        else if (!second_unit) begin
                            second_unit <= 1;
                            sample_index <= 0;
                        end
                    end
                    if (sample_fire) begin
                        done_bytes <= done_bytes + 22'd4;
                        if (row_pair_last) begin
                            // Release the bank only when the consumer has
                            // accepted its final staged word.
                            emitting <= 0;
                            bank_ready[emit_bank] <= 0;
                            emit_bank <= !emit_bank;
                            if (row_frame_last) state <= REPORT;
                        end
                    end
                    if (!emitting && !failed && !bad_reply && bank_ready[emit_bank]) begin
                        sample_index <= 0;
                        second_unit <= 0;
                        emitting <= 1;
                    end
                    if (failed && !fetching && !emitting && !row_valid) state <= REPORT;
                end
                REPORT: if (done_ready) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
