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
    localparam logic [32:0] LUMA_PITCH = 33'd3840;
    localparam logic [32:0] CHROMA_PITCH = 33'd1920;
    localparam logic [32:0] CHROMA_PLANE_BYTES = 33'd2073600;
    logic [32:0] luma_band_base, chroma_band_base, chroma_column_base, ar_step;
    logic fetching, emitting, fetch_bank, emit_bank, all_fetched;
    logic [1:0] bank_ready, bank_last;
    logic [6:0] offered, retired, offered_next, retired_next;
    logic failed, address_held, issue, receive, retire, bad_reply;
    logic [5:0] column;
    logic [6:0] band;
    logic [8:0] sample_index;
    logic second_unit;
    logic [63:0] row_top, row_bottom;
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

    // In the final band the source row pair is clamped before stepping
    // through the two UHD rows. After the bottom row, return to the same
    // pair's top row for each remaining padded output row.
    always_comb begin
        if (offered[6]) begin
            if (band == 67 && offered[0] && offered[3:1] >= 3)
                ar_step = -CHROMA_PITCH;
            else
                ar_step = CHROMA_PITCH;
        end else if (!offered[0]) begin
            ar_step = 33'd32;
        end else if (band == 67 && offered[1] && offered[5:2] >= 7) begin
            ar_step = -(LUMA_PITCH + 33'd32);
        end else begin
            ar_step = LUMA_PITCH - 33'd32;
        end
    end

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
    wire [1:0] read_octet = sample_index[8] ? {second_unit, sample_index[2]} : sample_index[3:2];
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

    // Each stripe stores one byte from each group of eight on a wide
    // write and selects the octet with its narrow synchronous read.
    // All eight selected bytes are available on the original capture edge.
    for (genvar side = 0; side < 2; side++) begin : paired_rows
        for (genvar stripe = 0; stripe < 8; stripe++) begin : stripes
            wire [3:0][7:0] write_stripe;
            logic [7:0] row_byte;
            for (genvar group = 0; group < 4; group++) begin : incoming_octets
                assign write_stripe[group] = pending_data[8*(8*group+stripe)+:8];
            end
            // Port A packs four octets on an accepted DDR return. Port B
            // captures one selected octet on the existing row capture edge.
            altsyncram #(
                .intended_device_family("Arria 10"), .lpm_type("altsyncram"),
                .operation_mode("DUAL_PORT"), .ram_block_type("M20K"),
                .width_a(32), .widthad_a(7), .numwords_a(128), .width_byteena_a(1),
                .width_b(8), .widthad_b(9), .numwords_b(512),
                .address_reg_b("CLOCK0"), .rdcontrol_reg_b("CLOCK0"),
                .outdata_reg_b("UNREGISTERED"),
                .clock_enable_input_a("BYPASS"), .clock_enable_input_b("BYPASS"),
                .clock_enable_output_b("BYPASS"),
                .read_during_write_mode_mixed_ports("DONT_CARE"),
                .power_up_uninitialized("TRUE")
            ) row_memory (
                .clock0(clk),
                .address_a(pending_address), .data_a(write_stripe), .byteena_a(1'b1),
                .wren_a(!reset && pending_valid && pending_bottom == (side == 1)),
                .address_b({read_address, read_octet}), .rden_b(row_capture), .q_b(row_byte)
            );
            if (side == 0)
                assign row_top[8*stripe+:8] = row_byte;
            else
                assign row_bottom[8*stripe+:8] = row_byte;
        end
    end

`ifndef SYNTHESIS
    always_ff @(posedge clk) if (!reset) begin
        if (line_write) begin
            assert (write_row < 48 && !bank_ready[fetch_bank])
                else $fatal(1, "write escaped the reserved fetch bank");
        end
        if (row_capture) begin
            assert (read_row < 48 && bank_ready[emit_bank] && sample_index[1:0] == 0)
                else $fatal(1, "read escaped the published emit bank");
        end
        if (pending_valid && row_capture) begin
            assert (pending_address[6] != emit_bank)
                else $fatal(1, "attempted a same-slot synchronous RAM collision");
        end
    end
`endif

    always_ff @(posedge clk) if (row_capture) begin
        row_pair_last <= second_unit && sample_index == 380;
        row_frame_last <= bank_last[emit_bank] && second_unit && sample_index == 380;
    end
    for (genvar lane = 0; lane < 4; lane++) begin : downsample
        logic [8:0] top_pair, bottom_pair;
        logic [9:0] rounded_sum;
        assign top_pair = 9'(row_top[16*lane+:8]) + 9'(row_top[16*lane+8+:8]);
        assign bottom_pair = 9'(row_bottom[16*lane+:8]) + 9'(row_bottom[16*lane+8+:8]);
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
                    luma_band_base <= luma_base;
                    chroma_band_base <= chroma_base;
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
                        if (issue && offered != 95) begin
                            case (offered)
                                7'd63: araddr <= chroma_column_base;
                                7'd79: araddr <= chroma_column_base + CHROMA_PLANE_BYTES;
                                default: araddr <= araddr + ar_step;
                            endcase
                        end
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
                        // Fill the first offer on the existing fetch-admission
                        // edge. The offered pointer advances only on AR fire.
                        araddr <= luma_band_base + {21'd0, column, 6'd0};
                        chroma_column_base <= chroma_band_base + {22'd0, column, 5'd0};
                        // The current fetch now owns both starting addresses.
                        // Prepare the next band's bases while this final column is in flight.
                        if (column == 59 && band < 67) begin
                            luma_band_base <= luma_band_base + 33'd122880;
                            chroma_band_base <= chroma_band_base + 33'd30720;
                        end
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
