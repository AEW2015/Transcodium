// Experimental write fence. Collect independent AXI writes, issue their native
// writes, then pipeline address-specific readbacks before returning any B.
// The configured EMIF returns native read data in command-acceptance order.
// Interleaving requires one response beat per native read command.
module hawkeye_emif_batch #(
    parameter bit PIPELINE_VERIFY = 1'b0,
    parameter bit ACCEPT_W_DURING_FLUSH = 1'b0,
    parameter int MEM_WIDTH = 256,
    parameter int MEM_ADDR_WIDTH = 25,
    parameter logic [63:0] BANK_BASE = 64'd0,
    parameter logic [63:0] RANGE_BASE = BANK_BASE,
    parameter logic [63:0] RANGE_SIZE = 64'h0100_0000,
    parameter int DEPTH = 8,
    parameter int READ_CHUNK = 1,
    parameter int READ_WINDOW = 1,
    parameter bit INTERLEAVE_READS = 0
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
    localparam int BANK_ADDRESS_BITS = MEM_ADDR_WIDTH + MEM_SHIFT;
    localparam logic [64:0] BANK_END = {1'b0, BANK_BASE} + (65'd1 << (MEM_ADDR_WIDTH + MEM_SHIFT));
    localparam logic [64:0] RANGE_END = {1'b0, RANGE_BASE} + {1'b0, RANGE_SIZE};
    localparam logic [63:0] WORD_FIRST = BANK_BASE > RANGE_BASE ? BANK_BASE : RANGE_BASE;
    localparam logic [64:0] WORD_END = BANK_END < RANGE_END ? BANK_END : RANGE_END;
    localparam logic [64:0] WORD_LAST = WORD_END - 65'd32;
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
    localparam int WORD_MATCH_PARTS = (BANK_ADDRESS_BITS - 5 + 15) / 16;
    logic [63:0] saved_address;
    logic saved_address_allowed;
    logic [WORD_MATCH_PARTS-1:0] saved_address_match[DEPTH];
    logic [6:0] saved_id;
    logic [255:0] saved_data;
    logic [31:0] saved_keep;
    logic duplicate_address;
    logic read_idle, read_ready, read_command, read_accept, read_return;
    logic priority_accept, verify_return;
    logic [MEM_ADDR_WIDTH-1:0] read_address;
    logic [6:0] read_burstcount;

    wire native_read, native_write;
    wire [MEM_ADDR_WIDTH-1:0] native_address;
    wire [MEM_WIDTH-1:0] native_writedata;
    wire [MEM_BYTES-1:0] native_byteenable;
    wire [6:0] native_burstcount;
    logic command_valid, command_write;
    wire native_ready = !command_valid || (calibrated && amm_ready);
    logic return_valid;
    logic [MEM_WIDTH-1:0] return_data;
    logic verification_pending;
    logic [INDEX_BITS-1:0] verified_index;
    logic [3:0] mismatch_groups;
    wire [INDEX_BITS-1:0] head_index = verify_fifo[verify_head[INDEX_BITS-1:0]];
    wire [INDEX_BITS-1:0] send_index = send[INDEX_BITS-1:0];
    wire [63:0] send_offset = address_pool[send_index] - BANK_BASE;
    wire [63:0] verify_offset = address_pool[head_index] - BANK_BASE;
    wire [255:0] aligned_read;
    wire capture_verify = state == READBACK && verify_return && verify_head < verify_tail;
    wire captured_verify, compare_verify;
    wire [INDEX_BITS-1:0] compare_index;
    wire [255:0] compare_data, compare_expected;
    wire [31:0] compare_keep;
    wire flush = count != 0 && (count == POOL_BITS'(DEPTH) || (&collect_wait) || duplicate_address);
    wire normal_admission = INTERLEAVE_READS || (state == COLLECT && !flush);
    wire priority_write = calibrated && state == WRITE_COMMANDS && send < count && touches_ddr[send_index];
    wire verification_read = calibrated && state == READBACK && send < count && touches_ddr[send_index];
    wire [MEM_ADDR_WIDTH-1:0] priority_address = send_offset[MEM_SHIFT +: MEM_ADDR_WIDTH];

    function automatic logic valid_word(input logic [63:0] address);
        return WORD_END >= {1'b0, WORD_FIRST} + 65'd32 && address[4:0] == 0 &&
               address >= WORD_FIRST && {1'b0, address} <= WORD_LAST;
    endfunction

    function automatic logic group_mismatch(input logic [63:0] expected, input logic [63:0] actual,
                                            input logic [7:0] keep);
        logic mismatch;
        mismatch = 0;
        for (int byte_lane = 0; byte_lane < 8; byte_lane++) begin
            mismatch |= keep[byte_lane] && expected[byte_lane*8 +: 8] != actual[byte_lane*8 +: 8];
        end
        return mismatch;
    endfunction

    function automatic logic [WORD_MATCH_PARTS-1:0] bank_word_match(
        input logic [63:0] pooled, incoming
    );
        logic [16*WORD_MATCH_PARTS-1:0] pooled_key, incoming_key;
        pooled_key = (16*WORD_MATCH_PARTS)'(pooled[BANK_ADDRESS_BITS-1:5]);
        incoming_key = (16*WORD_MATCH_PARTS)'(incoming[BANK_ADDRESS_BITS-1:5]);
        for (int part = 0; part < WORD_MATCH_PARTS; part++)
            bank_word_match[part] = pooled_key[part*16 +: 16] == incoming_key[part*16 +: 16];
    endfunction

    always_ff @(posedge clk) begin
        if (awvalid && awready) begin
            saved_address_allowed <= valid_word(awaddr);
            for (int slot = 0; slot < DEPTH; slot++)
                saved_address_match[slot] <= bank_word_match(address_pool[slot], awaddr);
        end
    end

    always_comb begin
        duplicate_address = 0;
        for (int slot = 0; slot < DEPTH; slot++)
            // A saved AW prevents another enqueue into the live pool.
            // Retirement clears count, so the old matches cannot affect the next batch.
            if (slot < int'(count) && touches_ddr[slot] && address_saved && saved_address_allowed &&
                (&saved_address_match[slot]))
                duplicate_address = 1;
    end

    assign awready = calibrated && state == COLLECT && !flush && !address_saved;
    // Reserve the existing ingress slot only while COLLECT and calibrated.
    // A saved W beat survives flush, readback, and B retirement. Its AW
    // partner and batch admission still follow the original flush rules.
    assign wready = calibrated && state == COLLECT && !data_saved &&
                    (ACCEPT_W_DURING_FLUSH || !flush);
    assign arready = read_ready && normal_admission;
    assign idle = calibrated && state == COLLECT && read_idle && count == 0 && !address_saved && !data_saved &&
                  !command_valid && !return_valid && !captured_verify && !verification_pending;
    assign bvalid = state == ACKNOWLEDGE;
    assign bresp = response_pool[send_index];
    assign bid = id_pool[send_index];

    // The command slot preserves acceptance order, including across native stalls.
    // The return side has no backpressure and captures each asserted native beat.
    assign amm_read = calibrated && command_valid && !command_write;
    assign amm_write = calibrated && command_valid && command_write;

    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            command_valid <= 0;
            return_valid <= 0;
        end else begin
            if (native_ready)
                command_valid <= native_read || native_write;
            return_valid <= amm_readdatavalid;
        end
    end

    always_ff @(posedge clk) begin
        if (native_ready && (native_read || native_write)) begin
            command_write <= native_write;
            amm_address <= native_address;
            amm_writedata <= native_writedata;
            amm_byteenable <= native_byteenable;
            amm_burstcount <= native_burstcount;
        end
        if (amm_readdatavalid)
            return_data <= amm_readdata;
    end

    // Valid AXI writes and verification reads are aligned to 32 bytes.
    // For physical DDR ports, use the whole word or one 256-bit half.
    if (MEM_WIDTH == 256 && BANK_BASE[4:0] == 0) begin : whole_word
        assign native_writedata = data_pool[send_index];
        assign native_byteenable = native_write ? keep_pool[send_index] : '1;
        assign aligned_read = return_data;
    end else if (MEM_WIDTH == 512 && BANK_BASE[4:0] == 0) begin : half_word
        assign native_writedata = send_offset[5] ? {data_pool[send_index], 256'd0} :
                                                {256'd0, data_pool[send_index]};
        assign native_byteenable = !native_write ? '1 :
                              (send_offset[5] ? {keep_pool[send_index], 32'd0} :
                                                {32'd0, keep_pool[send_index]});
        assign aligned_read = verify_offset[5] ? return_data[511:256] : return_data[255:0];
    end else begin : generic_lane
        wire [MEM_SHIFT-1:0] send_lane = send_offset[MEM_SHIFT-1:0];
        wire [MEM_SHIFT-1:0] verify_lane = verify_offset[MEM_SHIFT-1:0];
        assign native_writedata = MEM_WIDTH'(data_pool[send_index]) << {send_lane, 3'd0};
        assign native_byteenable = native_write ? MEM_BYTES'(keep_pool[send_index]) << send_lane : '1;
        assign aligned_read = 256'(return_data >> {verify_lane, 3'd0});
    end

    if (PIPELINE_VERIFY) begin : verify_pipeline
        logic valid;
        logic [INDEX_BITS-1:0] index;
        logic [255:0] actual, expected;
        logic [31:0] keep;

        // Retain the whole ordered write-readback response before comparing it.
        always_ff @(posedge clk or negedge reset_n) begin
            if (!reset_n)
                valid <= 0;
            else
                valid <= capture_verify;
        end
        always_ff @(posedge clk) begin
            if (capture_verify) begin
                index <= head_index;
                actual <= aligned_read;
                expected <= data_pool[head_index];
                keep <= keep_pool[head_index];
            end
        end
        assign captured_verify = valid;
        assign compare_verify = valid;
        assign compare_index = index;
        assign compare_data = actual;
        assign compare_expected = expected;
        assign compare_keep = keep;
    end else begin : direct_verify
        assign captured_verify = 1'b0;
        assign compare_verify = capture_verify;
        assign compare_index = head_index;
        assign compare_data = aligned_read;
        assign compare_expected = data_pool[head_index];
        assign compare_keep = keep_pool[head_index];
    end

    if (INTERLEAVE_READS) begin : interleaved
        assign native_burstcount = 7'd1;
        hawkeye_emif_command_mux #(.ADDRESS_WIDTH(MEM_ADDR_WIDTH)) command_port (
            .clk, .reset_n, .read_valid(read_command), .read_ready(read_accept), .read_address,
            .read_returned(read_return), .priority_valid(priority_write || verification_read),
            .priority_ready(priority_accept), .priority_write, .priority_address,
            .priority_returned(verify_return), .amm_read(native_read), .amm_write(native_write),
            .amm_address(native_address), .amm_ready(native_ready), .amm_readdatavalid(return_valid)
        );
    end else begin : separated
        assign native_burstcount = state == COLLECT ? read_burstcount : 7'd1;
        assign native_read = state == COLLECT ? read_command : verification_read;
        assign native_write = priority_write;
        assign native_address = state == COLLECT ? read_address : priority_address;
        assign read_accept = native_ready && state == COLLECT;
        assign read_return = return_valid && state == COLLECT;
        assign priority_accept = native_ready;
        assign verify_return = return_valid;
    end

    if (READ_WINDOW > 1) begin : pipelined_read
        assign read_burstcount = 1;
        hawkeye_emif_read_window #(.MEM_WIDTH(MEM_WIDTH), .MEM_ADDR_WIDTH(MEM_ADDR_WIDTH), .BANK_BASE(BANK_BASE),
                                   .RANGE_BASE(RANGE_BASE), .RANGE_SIZE(RANGE_SIZE), .DEPTH(READ_WINDOW)) read_path (
            .clk, .reset_n, .calibrated, .idle(read_idle),
            .arvalid(arvalid && normal_admission), .arready(read_ready), .araddr, .arlen, .arid,
            .rvalid, .rready, .rlast, .rresp, .rid, .rdata, .amm_read(read_command), .amm_address(read_address),
            .amm_ready(read_accept), .amm_readdatavalid(read_return),
            .amm_readdata(return_data)
        );
    end else begin : chunked_read
        hawkeye_emif_bridge #(.MEM_WIDTH(MEM_WIDTH), .MEM_ADDR_WIDTH(MEM_ADDR_WIDTH), .BANK_BASE(BANK_BASE),
                          .RANGE_BASE(RANGE_BASE), .RANGE_SIZE(RANGE_SIZE), .READ_CHUNK(READ_CHUNK)) read_path (
        .clk, .reset_n, .calibrated, .idle(read_idle),
        .awvalid(1'b0), .awready(), .awaddr(64'd0), .awid(7'd0),
        .wvalid(1'b0), .wready(), .wdata(256'd0), .wstrb(32'd0), .bvalid(), .bready(1'b0), .bresp(), .bid(),
        .arvalid(arvalid && normal_admission), .arready(read_ready), .araddr, .arlen, .arid,
        .rvalid, .rready, .rlast, .rresp, .rid, .rdata, .amm_read(read_command), .amm_write(),
        .amm_address(read_address), .amm_writedata(), .amm_byteenable(), .amm_burstcount(read_burstcount),
        .amm_ready(read_accept), .amm_readdatavalid(read_return),
        .amm_readdata(return_data)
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
            verification_pending <= 0;
        end else begin
            verification_pending <= compare_verify;
            if (compare_verify) begin
                verified_index <= compare_index;
                for (int group = 0; group < 4; group++) begin
                    mismatch_groups[group] <= group_mismatch(compare_expected[group*64 +: 64],
                        compare_data[group*64 +: 64], compare_keep[group*8 +: 8]);
                end
            end
            if (verification_pending && |mismatch_groups)
                response_pool[verified_index] <= AXI_SLVERR;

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
                        response_pool[count[INDEX_BITS-1:0]] <= saved_address_allowed ? AXI_OKAY : AXI_DECERR;
                        touches_ddr[count[INDEX_BITS-1:0]] <= saved_address_allowed && saved_keep != 0;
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
                    if (send == count && verify_head == verify_tail && !captured_verify && !verification_pending) begin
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
                        if (capture_verify)
                            verify_head <= verify_head + 1'b1;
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
