// Experimental write fence. Collect independent AXI writes, issue their native
// writes, then pipeline address-specific readbacks before returning any B.
// The configured EMIF returns native read data in command-acceptance order.
// Interleaving requires one response beat per native read command.
module hawkeye_emif_batch #(
    parameter int MEM_WIDTH = 256,
    parameter int MEM_ADDR_WIDTH = 25,
    parameter logic [63:0] BANK_BASE = 64'd0,
    parameter logic [63:0] RANGE_BASE = BANK_BASE,
    parameter logic [63:0] RANGE_SIZE = 64'h0100_0000,
    parameter int DEPTH = 8,
    parameter int READ_CHUNK = 1,
    parameter int READ_WINDOW = 1,
    parameter bit INTERLEAVE_READS = 0,
    parameter bit FIRST_AU_TRACE = 0
) (
    input logic clk,
    input logic reset_n,
    input logic calibrated,
    output logic idle,
    input logic awvalid,
    output logic awready,
    input logic [63:0] awaddr,
    input logic [6:0] awid,
    input logic wvalid,
    output logic wready,
    input logic [255:0] wdata,
    input logic [31:0] wstrb,
    output logic bvalid,
    input logic bready,
    output logic [1:0] bresp,
    output logic [6:0] bid,
    input logic arvalid,
    output logic arready,
    input logic [63:0] araddr,
    input logic [7:0] arlen,
    input logic [6:0] arid,
    output logic rvalid,
    input logic rready,
    output logic rlast,
    output logic [1:0] rresp,
    output logic [6:0] rid,
    output logic [255:0] rdata,

    output logic amm_read,
    output logic amm_write,
    output logic [MEM_ADDR_WIDTH-1:0] amm_address,
    output logic [MEM_WIDTH-1:0] amm_writedata,
    output logic [MEM_WIDTH/8-1:0] amm_byteenable,
    output logic [6:0] amm_burstcount,
    input logic amm_ready,
    input logic amm_readdatavalid,
    input logic [MEM_WIDTH-1:0] amm_readdata
);
    localparam int POOL_BITS = $clog2(DEPTH + 1);
    localparam int INDEX_BITS = DEPTH > 1 ? $clog2(DEPTH) : 1;
    localparam int MEM_BYTES = MEM_WIDTH / 8;
    localparam int MEM_SHIFT = $clog2(MEM_BYTES);
    localparam logic [64:0] BANK_END = {1'b0, BANK_BASE} + (65'd1 << (MEM_ADDR_WIDTH + MEM_SHIFT));
    localparam logic [64:0] RANGE_END = {1'b0, RANGE_BASE} + {1'b0, RANGE_SIZE};
    localparam logic [1:0] AXI_OKAY = 0, AXI_SLVERR = 2, AXI_DECERR = 3;
    typedef enum logic [1:0] {COLLECT, WRITE_COMMANDS, READBACK, ACKNOWLEDGE} state_t;
    state_t state;

    logic [255:0] data_pool[DEPTH];
    logic [31:0] keep_pool[DEPTH];
    logic [63:0] address_pool[DEPTH];
    logic [6:0] id_pool[DEPTH];
    logic [1:0] response_pool[DEPTH];
    logic [DEPTH-1:0] touches_ddr;
    logic [INDEX_BITS-1:0] verify_fifo[DEPTH];
    logic [POOL_BITS-1:0] count, send, verify_head, verify_tail;
    logic [2:0] collect_wait;
    logic address_saved, data_saved;
    logic [63:0] saved_address;
    logic [6:0] saved_id;
    logic [255:0] saved_data;
    logic [31:0] saved_keep;
    logic duplicate_address;
    logic read_idle, read_ready, read_command, read_accept, read_return;
    logic priority_accept, verify_return, trace_packet_accept;
    logic [MEM_ADDR_WIDTH-1:0] read_address;
    logic [6:0] read_burstcount;
    wire [INDEX_BITS-1:0] head_index = verify_fifo[verify_head[INDEX_BITS-1:0]];
    wire [INDEX_BITS-1:0] send_index = send[INDEX_BITS-1:0];
    wire [63:0] send_offset = address_pool[send_index] - BANK_BASE;
    wire [63:0] verify_offset = address_pool[head_index] - BANK_BASE;
    wire [MEM_SHIFT-1:0] send_lane = send_offset[MEM_SHIFT-1:0];
    wire [MEM_SHIFT-1:0] verify_lane = verify_offset[MEM_SHIFT-1:0];
    wire [MEM_WIDTH-1:0] aligned_read = amm_readdata >> {verify_lane, 3'd0};
    wire flush = count != 0 && (count == POOL_BITS'(DEPTH) || (&collect_wait) || duplicate_address);
    wire normal_admission = INTERLEAVE_READS || (state == COLLECT && !flush);
    wire priority_write = calibrated && state == WRITE_COMMANDS && send < count && touches_ddr[send_index];
    wire verification_read = calibrated && state == READBACK && send < count && touches_ddr[send_index];
    wire [MEM_ADDR_WIDTH-1:0] priority_address = send_offset[MEM_SHIFT +: MEM_ADDR_WIDTH];

    function automatic logic valid_word(input logic [63:0] address);
        logic [64:0] limit;
        limit = {1'b0, address} + 65'd32;
        return address[4:0] == 0 && address >= BANK_BASE && address >= RANGE_BASE &&
               limit <= BANK_END && limit <= RANGE_END;
    endfunction

    function automatic logic verify_bytes(input logic [255:0] expected, input logic [255:0] actual,
                                           input logic [31:0] keep);
        logic matching;
        matching = 1;
        for (int byte_lane = 0; byte_lane < 32; byte_lane++)
            if (keep[byte_lane] && expected[byte_lane*8 +: 8] != actual[byte_lane*8 +: 8])
                matching = 0;
        return matching;
    endfunction

    always_comb begin
        duplicate_address = 0;
        for (int slot = 0; slot < DEPTH; slot++)
            if (slot < int'(count) && touches_ddr[slot] && address_saved && address_pool[slot] == saved_address)
                duplicate_address = 1;
    end

    assign awready = calibrated && state == COLLECT && !flush && !address_saved;
    assign wready = calibrated && state == COLLECT && !flush && !data_saved;
    assign arready = read_ready && normal_admission;
    assign idle = calibrated && state == COLLECT && read_idle && count == 0 && !address_saved && !data_saved;
    assign bvalid = state == ACKNOWLEDGE;
    assign bresp = response_pool[send_index];
    assign bid = id_pool[send_index];
    assign amm_writedata = MEM_WIDTH'(data_pool[send_index]) << {send_lane, 3'd0};
    assign amm_byteenable = amm_write ? MEM_BYTES'(keep_pool[send_index]) << send_lane : '1;

    if (FIRST_AU_TRACE) begin : first_au_trace
        wire [49:0][31:0] csr;
        logic return_q, return_sample, codec_begin_q, codec_begin_sample;
        logic [INDEX_BITS-1:0] index_q, index_sample;
        logic [21:0] metadata_q, metadata_sample;
        logic [MEM_WIDTH-1:0] data_q, data_sample;
        wire [63:0] offset_sample;
        wire [31:0] keep_sample;
        wire [7:0] keep_lane_sample;
        wire [6:0] id_sample;
        wire [MEM_WIDTH-1:0] aligned_sample;
        localparam bit PACKET_SHADOW = MEM_WIDTH == 256 && BANK_BASE == 0;
        if (PACKET_SHADOW) begin : packet_shadow
            wire [46:0] entries[DEPTH];
            wire [7:0] saved_keep_lane;
            for (genvar lane = 0; lane < 8; ++lane) begin : decode_lane
                assign saved_keep_lane[lane] = saved_keep == (32'hf << (lane * 4));
            end
            for (genvar slot = 0; slot < DEPTH; ++slot) begin : entry
                // Shadow only the fields consumed by the passive observer.
                // Functional address/data/keep/ID pools and B remain independent.
                (* preserve *) logic [46:0] metadata;
                always_ff @(posedge clk) begin
                    if (state == COLLECT && !flush && address_saved && data_saved && count == POOL_BITS'(slot))
                        metadata <= {|saved_address[63:11] || saved_address[10:5] >= 6'd61,
                                     saved_address[10:5], saved_keep_lane, saved_keep};
                end
                assign entries[slot] = metadata;
            end
            (* preserve *) logic [46:0] trace_read_q;
            logic [6:0] trace_id_q;
            always_ff @(posedge clk) begin
                trace_read_q <= entries[index_q];
                trace_id_q <= id_pool[index_q];
            end
            assign offset_sample = {trace_read_q[46], 52'd0, trace_read_q[45:40], 5'd0};
            assign keep_lane_sample = trace_read_q[39:32];
            assign keep_sample = trace_read_q[31:0];
            assign id_sample = trace_id_q;
            assign aligned_sample = data_sample;
        end else begin : general_pool
            logic [63:0] address_q;
            logic [31:0] keep_q;
            logic [6:0] id_q;
            always_ff @(posedge clk) begin
                address_q <= address_pool[index_q];
                keep_q <= keep_pool[index_q];
                id_q <= id_pool[index_q];
            end
            assign offset_sample = address_q - BANK_BASE;
            assign keep_sample = keep_q;
            assign id_sample = id_q;
            assign keep_lane_sample = 8'd0;
            assign aligned_sample = data_sample >> {offset_sample[MEM_SHIFT-1:0], 3'd0};
        end

        // Cut the verification FIFO selection before reading the write pool.
        // Functional READBACK owns every pool entry through ACKNOWLEDGE, so
        // its fields remain live for this one-cycle delayed lookup. Keep the
        // read data and the codec-start boundary on the same two stages.
        always_ff @(posedge clk) begin
            if (!reset_n) begin
                return_q <= 1'b0;
                return_sample <= 1'b0;
                codec_begin_q <= 1'b0;
                codec_begin_sample <= 1'b0;
            end else begin
                return_q <= state == READBACK && verify_return && verify_head < verify_tail;
                return_sample <= return_q;
                codec_begin_q <= trace_packet_accept;
                codec_begin_sample <= READ_WINDOW > 1 ? trace_packet_accept : codec_begin_q;
            end
            index_q <= head_index;
            index_sample <= index_q;
            metadata_q <= {verify_return, amm_readdatavalid, priority_accept, state == READBACK,
                           verify_head < verify_tail, calibrated, 4'(verify_head), 4'(verify_tail),
                           4'(send), 4'(count)};
            metadata_sample <= metadata_q;
            data_q <= amm_readdata;
            data_sample <= data_q;
        end

        p8_stored_au_trace #(.KEEP_PREDECODED(PACKET_SHADOW)) observation (
            .clk, .rst(!reset_n),
            .verified_write(return_sample && id_sample == 7'h7f),
            .codec_began(codec_begin_sample),
            .offset(offset_sample), .keep(keep_sample), .keep_lanes(keep_lane_sample), .readback(aligned_sample[255:0]),
            .verify_metadata({metadata_sample, 3'(index_sample), id_sample}),
            .csr
        );
        hawkeye_ingress_trace_jtag #(.INSTANCE(21), .WORDS(50), .PIPELINE_READOUT(1)) stored_diag (.clk, .rst(!reset_n), .csr);
    end

    if (INTERLEAVE_READS) begin : interleaved
        assign amm_burstcount = 7'd1;
        hawkeye_emif_command_mux #(.ADDRESS_WIDTH(MEM_ADDR_WIDTH)) command_port (
            .clk, .reset_n, .read_valid(read_command), .read_ready(read_accept), .read_address,
            .read_returned(read_return), .priority_valid(priority_write || verification_read),
            .priority_ready(priority_accept), .priority_write, .priority_address,
            .priority_returned(verify_return), .amm_read, .amm_write, .amm_address, .amm_ready, .amm_readdatavalid
        );
    end else begin : separated
        assign amm_burstcount = state == COLLECT ? read_burstcount : 7'd1;
        assign amm_read = state == COLLECT ? read_command : verification_read;
        assign amm_write = priority_write;
        assign amm_address = state == COLLECT ? read_address : priority_address;
        assign read_accept = amm_ready && state == COLLECT;
        assign read_return = amm_readdatavalid && state == COLLECT;
        assign priority_accept = amm_ready;
        assign verify_return = amm_readdatavalid;
    end

    if (READ_WINDOW > 1) begin : pipelined_read
        assign read_burstcount = 1;
        hawkeye_emif_read_window #(.MEM_WIDTH(MEM_WIDTH), .MEM_ADDR_WIDTH(MEM_ADDR_WIDTH), .BANK_BASE(BANK_BASE),
                                   .RANGE_BASE(RANGE_BASE), .RANGE_SIZE(RANGE_SIZE), .DEPTH(READ_WINDOW)) read_path (
            .clk, .reset_n, .calibrated, .idle(read_idle),
            .arvalid(arvalid && normal_admission), .arready(read_ready), .araddr, .arlen, .arid,
            .rvalid, .rready, .rlast, .rresp, .rid, .rdata, .amm_read(read_command), .amm_address(read_address),
            .amm_ready(read_accept), .amm_readdatavalid(read_return),
            .amm_readdata, .trace_packet_accept
        );
    end else begin : chunked_read
        assign trace_packet_accept = arvalid && arready && arid == 0 && araddr < 64'd1952;
        hawkeye_emif_bridge #(.MEM_WIDTH(MEM_WIDTH), .MEM_ADDR_WIDTH(MEM_ADDR_WIDTH), .BANK_BASE(BANK_BASE),
                          .RANGE_BASE(RANGE_BASE), .RANGE_SIZE(RANGE_SIZE), .READ_CHUNK(READ_CHUNK)) read_path (
        .clk, .reset_n, .calibrated, .idle(read_idle),
        .awvalid(1'b0), .awready(), .awaddr(64'd0), .awid(7'd0),
        .wvalid(1'b0), .wready(), .wdata(256'd0), .wstrb(32'd0), .bvalid(), .bready(1'b0), .bresp(), .bid(),
        .arvalid(arvalid && normal_admission), .arready(read_ready), .araddr, .arlen, .arid,
        .rvalid, .rready, .rlast, .rresp, .rid, .rdata, .amm_read(read_command), .amm_write(),
        .amm_address(read_address), .amm_writedata(), .amm_byteenable(), .amm_burstcount(read_burstcount),
        .amm_ready(read_accept), .amm_readdatavalid(read_return),
        .amm_readdata
        );
    end

    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            state <= COLLECT;
            count <= 0;
            send <= 0;
            verify_head <= 0;
            verify_tail <= 0;
            collect_wait <= 0;
            address_saved <= 0;
            data_saved <= 0;
            touches_ddr <= 0;
        end else begin
            if (awvalid && awready) begin
                address_saved <= 1;
                saved_address <= awaddr;
                saved_id <= awid;
            end
            if (wvalid && wready) begin
                data_saved <= 1;
                saved_data <= wdata;
                saved_keep <= wstrb;
            end
            case (state)
                COLLECT: begin
                    if (flush && (INTERLEAVE_READS || read_idle)) begin
                        send <= 0;
                        state <= WRITE_COMMANDS;
                    end else if (!flush && address_saved && data_saved) begin
                        address_pool[count[INDEX_BITS-1:0]] <= saved_address;
                        id_pool[count[INDEX_BITS-1:0]] <= saved_id;
                        data_pool[count[INDEX_BITS-1:0]] <= saved_data;
                        keep_pool[count[INDEX_BITS-1:0]] <= saved_keep;
                        response_pool[count[INDEX_BITS-1:0]] <= valid_word(saved_address) ? AXI_OKAY : AXI_DECERR;
                        touches_ddr[count[INDEX_BITS-1:0]] <= valid_word(saved_address) && saved_keep != 0;
                        address_saved <= 0;
                        data_saved <= 0;
                        count <= count + 1'b1;
                        collect_wait <= 0;
                    end else if (count != 0 && !(&collect_wait)) begin
                        collect_wait <= collect_wait + 1'b1;
                    end
                end
                WRITE_COMMANDS: begin
                    if (send == count) begin
                        send <= 0;
                        verify_head <= 0;
                        verify_tail <= 0;
                        state <= READBACK;
                    end else if (!touches_ddr[send_index] || (priority_write && priority_accept)) begin
                        send <= send + 1'b1;
                    end
                end
                READBACK: begin
                    if (send == count && verify_head == verify_tail) begin
                        send <= 0;
                        state <= ACKNOWLEDGE;
                    end else begin
                        if (send < count && !touches_ddr[send_index])
                            send <= send + 1'b1;
                        if (verification_read && priority_accept) begin
                            verify_fifo[verify_tail[INDEX_BITS-1:0]] <= send_index;
                            verify_tail <= verify_tail + 1'b1;
                            send <= send + 1'b1;
                        end
                        if (verify_return && verify_head < verify_tail) begin
                            if (!verify_bytes(data_pool[head_index], aligned_read[255:0], keep_pool[head_index]))
                                response_pool[head_index] <= AXI_SLVERR;
                            verify_head <= verify_head + 1'b1;
                        end
                    end
                end
                ACKNOWLEDGE: if (bready) begin
                    if (send + 1'b1 == count) begin
                        count <= 0;
                        collect_wait <= 0;
                        state <= COLLECT;
                    end else begin
                        send <= send + 1'b1;
                    end
                end
                default: state <= COLLECT;
            endcase
        end
    end
endmodule
