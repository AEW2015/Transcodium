// Isolated fixed-slot adapter. Commands, the upload terminal and the decoder
// handoff use the PLD clock. The donor writer owns all memory clock crossings.
module p4v2_prores_aligned_ingress (
    input  logic clk, memory_clk, rst, host_abort, permitted, dual_packet,
    input  logic [15:0] requester_id,
    input  logic credit_valid,
    input  logic [18:0] credit_data,

    input  logic session_valid,
    input  logic [31:0] active_session,
    input  logic command_valid,
    output logic command_ready,
    input  logic [31:0] command_session, command_generation,
    input  logic [63:0] command_host_address,
    input  logic [31:0] command_host_capacity,
    input  logic [23:0] command_ddr_offset, command_logical_bytes,
    input  logic [24:0] command_bytes,
    output logic done_valid, done_error, quarantined,
    input  logic done_ready,
    output logic [2:0] done_status,

    output logic seal_valid,
    output logic [23:0] seal_logical_bytes,
    output logic [24:0] seal_transfer_bytes,
    output logic [31:0] seal_session, seal_generation,
    input  logic stage_valid,
    output logic stage_ready,
    input  logic [23:0] stage_bytes,
    input  logic [31:0] stage_session, stage_generation,
    output logic decoder_valid,
    input  logic decoder_ready,
    output logic [23:0] decoder_bytes,
    input  logic decoder_release,
    input  logic [31:0] release_session, release_generation,

    output logic tx_valid, tx_last,
    input  logic tx_ready,
    output logic [127:0] tx_data,
    output logic [15:0] tx_keep,
    input  logic rx_valid, rx_last,
    output logic rx_ready,
    input  logic [127:0] rx_data,
    input  logic [15:0] rx_keep,

    output logic session_reset, idle, faulted,
    output logic store_valid, store_ready, store_retired, store_error,
    output logic [32:0] store_address,
    output logic [255:0] store_data,
    output logic awvalid,
    input  logic awready,
    output logic [32:0] awaddr,
    output logic [6:0] awid,
    output logic [7:0] awlen,
    output logic [2:0] awsize,
    output logic [1:0] awburst,
    output logic wvalid,
    input  logic wready,
    output logic [255:0] wdata,
    output logic [31:0] wstrb,
    output logic wlast,
    input  logic bvalid,
    output logic bready,
    input  logic [6:0] bid,
    input  logic [1:0] bresp
);
    typedef enum logic [2:0] {EMPTY, CHECK, LAUNCH, UPLOAD, ABORT_DRAIN, COMPLETE} state_t;
    localparam logic [2:0] OK = 0, DESCRIPTOR = 1, DMA = 2, CONTENT = 3, CANCELLED = 4;
    state_t state;

    logic [63:0] host_address;
    logic [31:0] host_capacity, last_generation;
    logic [23:0] ddr_offset;
    logic [19:0] retired_words;
    logic native_ready, native_done, native_error, native_terminal;
    logic sealed, decoder_busy, cancelled, header_seen, content_error, latched_dual;
    logic check_valid, check_bad;
    logic [31:0] tail_mask, nonzero_lanes;

    // All fields below remain captured until the decoder releases the slot.
    wire session_current = session_valid && active_session != 0 && active_session == seal_session;
    wire stage_matches = stage_session == seal_session && stage_generation == seal_generation &&
                         stage_bytes == seal_logical_bytes;
    wire offset_valid = ddr_offset == 0 || (latched_dual && ddr_offset == 24'h400000);
    wire [23:0] store_offset = store_address[23:0] - ddr_offset;
    wire descriptor_ok = seal_generation > last_generation && offset_valid &&
                         seal_logical_bytes >= 24'd36 &&
                         seal_transfer_bytes <= (latched_dual ? 25'h03fff80 : 25'h0800000) &&
                         seal_transfer_bytes == (({1'b0, seal_logical_bytes} + 25'd127) & 25'h1ffff80) &&
                         host_address[6:0] == 0 && host_capacity >= 32'(seal_transfer_bytes);
    wire store_fire = store_valid && store_ready;
    wire first_word = store_offset == 0;
    wire tail_word = store_offset[23:5] == seal_logical_bytes[23:5];
    wire after_tail_word = store_offset[23:5] > seal_logical_bytes[23:5];
    wire [31:0] frame_header_bytes = {store_data[7:0], store_data[15:8], store_data[23:16], store_data[31:24]};
    wire bad_header = first_word && frame_header_bytes != 32'(seal_logical_bytes);
    wire bad_padding = (tail_word && |(tail_mask & nonzero_lanes)) ||
                       (after_tail_word && |nonzero_lanes);
    wire launch_valid = state == LAUNCH && session_current && permitted && !session_reset;

    for (genvar lane = 0; lane < 32; lane++) begin : lanes
        assign nonzero_lanes[lane] = |store_data[8*lane +: 8];
    end

    assign native_terminal = state == UPLOAD && native_done && idle && !session_reset;
    assign command_ready = !rst && !session_reset && !quarantined && state == EMPTY && !sealed && !decoder_busy;
    assign done_valid = !rst && state == COMPLETE;
    assign done_error = done_status != OK;
    assign seal_valid = !rst && !session_reset && sealed && session_current;
    assign stage_ready = seal_valid && stage_matches && decoder_ready;
    assign decoder_valid = seal_valid && stage_matches && stage_valid;
    assign decoder_bytes = seal_logical_bytes;

    p4v2_gts_aligned_h2d_axi #(.AXI_ID(7'd5), .MAX_PENDING_B(4)) transport (
        .command_valid(launch_valid), .command_ready(native_ready),
        .command_host_address(host_address), .command_host_capacity(host_capacity),
        .command_ddr_offset(ddr_offset), .command_bytes(seal_transfer_bytes),
        .done_valid(native_done), .done_error(native_error), .done_ready(native_terminal), .*
    );

    always_ff @(posedge clk) begin
        if (rst) begin
            state <= EMPTY;
            last_generation <= 0;
            sealed <= 0;
            decoder_busy <= 0;
        end else begin
            if (!session_current || session_reset) sealed <= 0;
            if (decoder_valid && decoder_ready) begin
                sealed <= 0;
                decoder_busy <= 1;
            end
            if (decoder_release && decoder_busy && release_session == seal_session &&
                release_generation == seal_generation) decoder_busy <= 0;

            case (state)
                EMPTY: if (command_valid && command_ready) begin
                    seal_session <= command_session;
                    seal_generation <= command_generation;
                    seal_logical_bytes <= command_logical_bytes;
                    seal_transfer_bytes <= command_bytes;
                    ddr_offset <= command_ddr_offset;
                    latched_dual <= dual_packet;
                    host_address <= command_host_address;
                    host_capacity <= command_host_capacity;
                    state <= CHECK;
                end
                CHECK: begin
                    if (descriptor_ok && session_current && permitted && !session_reset) begin
                        for (int lane = 0; lane < 32; lane++)
                            tail_mask[lane] <= 5'(lane) >= seal_logical_bytes[4:0];
                        state <= LAUNCH;
                    end else begin
                        done_status <= DESCRIPTOR;
                        state <= COMPLETE;
                    end
                end
                LAUNCH: begin
                    if (!launch_valid) begin
                        done_status <= CANCELLED;
                        state <= COMPLETE;
                    end else if (native_ready) begin
                        last_generation <= seal_generation;
                        retired_words <= 0;
                        header_seen <= 0;
                        content_error <= 0;
                        check_valid <= 0;
                        cancelled <= 0;
                        state <= UPLOAD;
                    end
                end
                UPLOAD: begin
                    if (!session_current) cancelled <= 1;
                    if (store_retired) retired_words <= retired_words + 1'b1;
                    check_valid <= store_fire;
                    if (store_fire) begin
                        check_bad <= bad_header || bad_padding || {1'b0,store_offset} >= seal_transfer_bytes;
                        if (first_word) header_seen <= 1;
                    end
                    if (check_valid && check_bad) content_error <= 1;
                    if (session_reset) begin
                        state <= ABORT_DRAIN;
                    end else if (native_terminal) begin
                        if (cancelled || !session_current) done_status <= CANCELLED;
                        else if (native_error || retired_words != seal_transfer_bytes[24:5])
                            done_status <= DMA;
                        else if (!header_seen || content_error || (check_valid && check_bad))
                            done_status <= CONTENT;
                        else begin
                            done_status <= OK;
                            sealed <= 1;
                        end
                        state <= COMPLETE;
                    end
                end
                ABORT_DRAIN: if (!session_reset && idle) begin
                    done_status <= CANCELLED;
                    state <= COMPLETE;
                end
                COMPLETE: if (done_ready) state <= EMPTY;
                default: state <= EMPTY;
            endcase
        end
    end

`ifndef SYNTHESIS
    assert property (@(posedge clk) disable iff (rst) seal_valid |-> idle && (done_status == OK));
    assert property (@(posedge clk) disable iff (rst) decoder_busy |-> !command_ready);
`endif
endmodule
