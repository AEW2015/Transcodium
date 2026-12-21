/* verilator lint_off BLKSEQ */
module sony_recon_cdc_tb;
    timeunit 1fs;
    timeprecision 1fs;

    localparam logic [1:0] BEGIN_MB = 0, COEFF = 1, DRAIN = 2;
    localparam int SPARSE = 0, BURST = 1, EARLY_FAULT = 2, COMMIT_FAULT = 3, STALE = 4, RECOVERY = 5, CANCEL = 6;
    typedef struct packed {
        logic [1:0] kind;
        logic [7:0] epoch;
        logic [15:0] address;
        logic i8, last;
        logic [4:0] index;
        logic [255:0] levels;
    } token_t;
    typedef struct packed {
        token_t payload;
        bit drop;
    } expected_t;
    typedef struct packed {
        int sent, begins, coeffs, drops, drains;
        int exposed, hidden, full, peak, held_begin, held_coeff, held_done;
        time reverse_fs;
    } counters_t;

    logic reset_n = 1, entropy_clk = 0, recon_clk = 0;
    logic in_valid = 0, in_ready, done_valid, done_ready = 0, done_error;
    logic begin_valid, begin_ready = 0, coeff_valid, coeff_ready = 0;
    logic [7:0] done_epoch;
    logic [15:0] done_address;
    logic recon_idle = 0, recon_fault = 0, recon_failed;
    token_t drive, receive;
    bit drop_drive = 0;
    counters_t count [7];
    expected_t sent [50000];
    int wr_pos = 0, rd_pos = 0, scenario = SPARSE;
    int seed = 0, phase_fs = 151397, drain_edges = 0;
    int unsigned slow_rng, fast_rng;
    time reply_commit;
    int cancelled;
    bit held_in, held_begin, held_coeff, held_done, seen_reply;
    token_t held_input, held_recon;
    logic [24:0] held_receipt;

    avc_sony_recon_cdc dut (
        .reset_n, .entropy_clk, .recon_clk, .in_valid, .in_ready,
        .in_kind(drive.kind), .in_epoch(drive.epoch), .in_address(drive.address), .in_i8(drive.i8),
        .in_last(drive.last), .in_index(drive.index), .in_levels(drive.levels),
        .done_valid, .done_ready, .done_epoch, .done_address, .done_error,
        .begin_valid, .begin_ready, .coeff_valid, .coeff_ready,
        .recon_epoch(receive.epoch), .recon_address(receive.address), .recon_i8(receive.i8),
        .recon_last(receive.last), .recon_index(receive.index), .recon_levels(receive.levels),
        .recon_idle, .recon_fault, .recon_failed
    );
    assign receive.kind = dut.read_kind;

    // Three half-edges span exactly 10 ns. The 125 MHz clock has an
    // independent phase, with no coincident scoreboarding edges.
    initial forever begin
        #3333333 entropy_clk = !entropy_clk;
        #3333333 entropy_clk = !entropy_clk;
        #3333334 entropy_clk = !entropy_clk;
    end
    initial begin
        if ($value$plusargs("PHASE_FS=%d", phase_fs)) begin end
        #(phase_fs);
        forever #4000000 recon_clk = !recon_clk;
    end

    function automatic int unsigned advance(input int unsigned value);
        int unsigned mixed;
        mixed = value ^ (value << 13);
        mixed = mixed ^ (mixed >> 17);
        return mixed ^ (mixed << 5);
    endfunction

    always @(negedge recon_clk) begin
        slow_rng = advance(slow_rng);
        begin_ready = reset_n && scenario != CANCEL && (scenario != BURST || slow_rng[2:0] >= 2);
        coeff_ready = reset_n && scenario != CANCEL && (scenario != BURST || slow_rng[6:4] >= 2);
        recon_idle = 1'b1;
        recon_fault = 1'b0;
        if (reset_n && dut.request_valid && receive.kind == DRAIN &&
            scenario inside {EARLY_FAULT, COMMIT_FAULT}) begin
            ++drain_edges;
            recon_idle = drain_edges >= 9;
            recon_fault = (scenario == EARLY_FAULT && drain_edges == 2) ||
                          (scenario == COMMIT_FAULT && drain_edges == 9);
        end
    end

    always @(posedge entropy_clk) begin
        if (!reset_n) begin
            held_in = 0;
            held_done = 0;
            seen_reply = 0;
        end else begin
            if (held_in && (!in_valid || drive != held_input)) $fatal(1, "source changed a stalled token");
            if (held_done && (!done_valid || {done_epoch, done_address, done_error} != held_receipt))
                $fatal(1, "receipt changed during an entropy-side stall");
            held_in = in_valid && !in_ready;
            held_done = done_valid && !done_ready;
            held_input = drive;
            held_receipt = {done_epoch, done_address, done_error};
            if (held_in && !dut.sealed) ++count[scenario].full;
            if (held_done) ++count[scenario].held_done;
            if (in_valid && in_ready) begin
                if (wr_pos >= $size(sent)) $fatal(1, "exhausted scoreboard");
                sent[wr_pos] = '{drive, drop_drive};
                ++wr_pos;
                ++count[scenario].sent;
                if (wr_pos-rd_pos > count[scenario].peak) count[scenario].peak = wr_pos-rd_pos;
                if (wr_pos-rd_pos > 16) $fatal(1, "FIFO exceeded its hard depth");
            end
            if (done_valid && !seen_reply) begin
                if (reply_commit == 0 || rd_pos != wr_pos || in_ready)
                    $fatal(1, "receipt announced before the slow-domain drain");
                count[scenario].reverse_fs = $time - reply_commit;
                seen_reply = 1;
            end
            if (done_valid && done_ready) seen_reply = 0;
        end
    end

    always @(posedge recon_clk) begin : scoreboard
        bit sink_ready;
        expected_t expected;
        if (!reset_n) begin
            held_begin = 0;
            held_coeff = 0;
        end else begin
            if (held_begin && (!begin_valid || receive != held_recon))
                $fatal(1, "admission changed under backpressure");
            if (held_coeff && (!coeff_valid || receive != held_recon))
                $fatal(1, "coefficient changed under backpressure");
            held_begin = begin_valid && !begin_ready;
            held_coeff = coeff_valid && !coeff_ready;
            held_recon = receive;
            if (held_begin) ++count[scenario].held_begin;
            if (held_coeff) ++count[scenario].held_coeff;
            if (begin_valid && coeff_valid) $fatal(1, "same token offered twice");
            if (wr_pos > rd_pos) begin
                expected = sent[rd_pos];
                case (expected.payload.kind)
                    BEGIN_MB: sink_ready = begin_ready || expected.drop;
                    COEFF:    sink_ready = coeff_ready || expected.drop;
                    default:  sink_ready = recon_idle;
                endcase
                if (!dut.request_valid) begin
                    if (sink_ready) ++count[scenario].exposed;
                    else ++count[scenario].hidden;
                end
            end
            if (dut.read_fire) begin
                if (rd_pos == wr_pos || receive != expected.payload)
                    $fatal(1, "FIFO changed token order or data at %0d", rd_pos);
                ++rd_pos;
                if (expected.drop) begin
                    if (begin_valid || coeff_valid) $fatal(1, "stale token was exposed to reconstruction");
                    ++count[scenario].drops;
                end else case (receive.kind)
                    BEGIN_MB: begin
                        if (!begin_valid || !begin_ready) $fatal(1, "lost macroblock admission");
                        ++count[scenario].begins;
                    end
                    COEFF: begin
                        if (!coeff_valid || !coeff_ready) $fatal(1, "lost accepted coefficient");
                        ++count[scenario].coeffs;
                    end
                    DRAIN: begin
                        if (!recon_idle || begin_valid || coeff_valid) $fatal(1, "early drain");
                        if ((scenario inside {EARLY_FAULT, COMMIT_FAULT, STALE}) != recon_failed)
                            $fatal(1, "fault status on the drain edge differs");
                        reply_commit = $time;
                        ++count[scenario].drains;
                    end
                    default: $fatal(1, "unexpected token kind");
                endcase
            end
        end
    end

    task automatic send(input token_t token, input bit drop = 0);
        fast_rng = advance(fast_rng);
        if (scenario == SPARSE) repeat (8) @(negedge entropy_clk);
        if (scenario == BURST && fast_rng[3:0] == 0) repeat (2) @(negedge entropy_clk);
        in_valid = 1;
        drive = token;
        drop_drive = drop;
        do @(posedge entropy_clk); while (!in_ready);
        @(negedge entropy_clk);
        in_valid = 0;
    endtask

    function automatic token_t token_for(input logic [1:0] kind, input int epoch, address, block_index);
        token_t token;
        int unsigned levels;
        token.kind = kind;
        token.epoch = 8'(epoch);
        token.address = 16'(address);
        token.i8 = address[0];
        token.last = kind == COEFF && block_index == 9;
        token.index = 5'(block_index + (token.i8 ? 4 : 17));
        levels = 32'(epoch ^ address << 9 ^ block_index << 20);
        for (int word = 0; word < 8; ++word) begin
            levels = advance(levels);
            token.levels[32*word +: 32] = levels;
        end
        return token;
    endfunction

    task automatic run_epoch(input int mode, epoch, first, blocks);
        bit expect_error;
        scenario = mode;
        reply_commit = 0;
        drain_edges = 0;
        expect_error = mode inside {EARLY_FAULT, COMMIT_FAULT, STALE};
        if (mode == STALE) send(token_for(BEGIN_MB, epoch-1, first, 0), 1);
        for (int address = first; address < first+blocks; ++address) begin
            send(token_for(BEGIN_MB, epoch, address, 0));
            for (int item = 0; item < 10; ++item) begin
                if (mode == STALE && address == first && item == 3)
                    send(token_for(COEFF, epoch-1, address, item), 1);
                send(token_for(COEFF, epoch, address, item));
            end
        end
        send(token_for(DRAIN, epoch, first+blocks-1, 0));
        wait (done_valid);
        repeat (6) @(negedge entropy_clk);
        done_ready = 1;
        @(posedge entropy_clk);
        if (!done_valid || done_epoch != 8'(epoch) || done_address != 16'(first+blocks-1) ||
            done_error != expect_error || in_ready)
            $fatal(1, "wrong or early epoch completion");
        @(negedge entropy_clk);
        done_ready = 0;
        if (count[mode].begins != blocks || count[mode].coeffs != blocks*10 ||
            count[mode].drains != 1 || count[mode].drops != 2 * int'(mode == STALE) || count[mode].held_done < 5)
            $fatal(1, "case %0d lost delivery or fault coverage", mode);
    endtask

    task automatic reset_pair;
        #1111100 reset_n = 0;
        #41000000 reset_n = 1;
        repeat (5) @(negedge entropy_clk);
    endtask

    initial begin
        if ($value$plusargs("SEED=%d", seed)) begin end
        slow_rng = 32'h15c4e7af ^ 32'(seed);
        fast_rng = 32'hb10687d7 ^ 32'(seed);
        reset_pair();
        run_epoch(SPARSE, 249, 0, 24);
        run_epoch(BURST, 250, 12000, 4080);
        run_epoch(EARLY_FAULT, 251, 80, 8);
        run_epoch(COMMIT_FAULT, 252, 80, 8);
        run_epoch(STALE, 253, 80, 8);
        scenario = CANCEL;
        repeat (10) @(negedge entropy_clk);
        send(token_for(BEGIN_MB, 254, 80, 0));
        send(token_for(COEFF, 254, 80, 0));
        wait (begin_valid);
        repeat (6) @(negedge entropy_clk);
        cancelled = wr_pos-rd_pos;
        if (cancelled != 2 || !begin_valid || done_valid) $fatal(1, "reset lacks queued and held tokens");
        fork
            reset_pair();
            begin
                wait (!reset_n);
                rd_pos = wr_pos;
            end
        join
        if (begin_valid || coeff_valid || done_valid || recon_failed) $fatal(1, "reset leaked old ownership");
        run_epoch(RECOVERY, 0, 80, 8);
        if (count[BURST].peak != 16 || count[BURST].full == 0 || count[BURST].held_coeff == 0 ||
            count[BURST].hidden == 0 || count[BURST].exposed == 0 || count[SPARSE].peak != 1 ||
            count[SPARSE].exposed <= 2 * count[SPARSE].sent || count[CANCEL].held_begin < 2)
            $fatal(1, "insufficient full, stalled, sparse or amortized exposure");
        for (int mode = SPARSE; mode <= RECOVERY; ++mode)
            $display("RECON_CDC %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d",
                     mode, count[mode].sent, count[mode].begins, count[mode].coeffs, count[mode].drops,
                     count[mode].drains, count[mode].exposed, count[mode].hidden, count[mode].full, count[mode].peak,
                     count[mode].held_begin, count[mode].held_coeff, count[mode].held_done, count[mode].reverse_fs);
        $display("RECON_CDC_PASS %0d %0d %0d", seed, phase_fs, cancelled);
        $finish;
    end

    initial begin
        #2ms;
        $fatal(1, "dual-clock scoreboard watchdog");
    end
endmodule
/* verilator lint_on BLKSEQ */
