// Group at most four disjoint Bank A writes before their ordered readbacks.
// Flush on a repeated line, skipped request or empty queue. Keep every
// successful B response behind the corresponding masked verification.
module m6_stream_bank #(
    parameter int MEM_WIDTH=256, MEM_ADDR_WIDTH=25, DEPTH=32, READ_WINDOW=32, READ_CHUNK=1,
    parameter logic [63:0] BANK_BASE=0, RANGE_BASE=BANK_BASE, RANGE_SIZE=64'h07000000,
    parameter bit INTERLEAVE_READS=1, GATHER=0
) (
    input logic clk,reset_n,calibrated,output logic idle, fault,
    input logic awvalid,output logic awready,input logic [63:0] awaddr,input logic [6:0] awid,
    input logic wvalid,output logic wready,input logic [255:0] wdata,input logic [31:0] wstrb,
    output logic bvalid,input logic bready,output logic [1:0] bresp,output logic [6:0] bid,
    input logic arvalid,output logic arready,input logic [63:0] araddr,input logic [7:0] arlen,
    input logic [6:0] arid,output logic rvalid,input logic rready,output logic rlast,
    output logic [1:0] rresp,output logic [6:0] rid,output logic [255:0] rdata,
    output logic amm_read,amm_write,output logic [MEM_ADDR_WIDTH-1:0] amm_address,
    output logic [255:0] amm_writedata,output logic [31:0] amm_byteenable,
    output logic [6:0] amm_burstcount,input logic amm_ready,amm_readdatavalid,
    input logic [255:0] amm_readdata
);
    localparam int B=$clog2(DEPTH);
    initial begin
        if (DEPTH<2 || (1<<B)!=DEPTH || MEM_WIDTH!=256 || MEM_ADDR_WIDTH!=25 ||
            BANK_BASE!=0 || READ_CHUNK!=1 || !INTERLEAVE_READS || READ_WINDOW<2 ||
            (READ_WINDOW & (READ_WINDOW-1))!=0 || RANGE_SIZE>64'h40000000-RANGE_BASE ||
            RANGE_BASE>=64'h40000000 || RANGE_SIZE<32)
            $fatal(1,"unsupported Bank A geometry");
    end
    // A bank session starts after synchronized calibration. Capture loss
    // asynchronously so a stopped clock or a short drop cannot permit reuse.
    // Delay admission/fault reporting until the live token has settled.
    wire healthy = reset_n && calibrated;
    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION \"FORCED IF ASYNCHRONOUS\"" *)
    logic [1:0] calibration_sync;
    logic started, report_session, session_live;
    wire start_session = calibration_sync[1] && !started;
    wire online = healthy && report_session && session_live;

    always_ff @(posedge clk or negedge healthy) begin
        if (!healthy) begin
            calibration_sync <= 0;
            session_live <= 0;
        end else begin
            calibration_sync <= {calibration_sync[0], 1'b1};
            if (start_session)
                session_live <= 1;
        end
    end
    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            started <= 0;
            report_session <= 0;
        end else begin
            if (start_session)
                started <= 1;
            report_session <= started;
        end
    end
    assign fault = reset_n && report_session && !session_live;

    logic address_full, data_full, flushing, yield_read;
    logic [1:0] put, get, verify_at, read_left;
    logic [2:0] queued, unverified;
    logic [24:0] line_q[4], verify_line[4];
    logic [6:0] id_q[4];
    // In AW order. Bit i compares this line with the (i+1)th preceding AW.
    logic [24:0] prior_aw[3];
    logic [2:0] matches_q[4];
    logic [255:0] payload_q[4];
    logic [31:0] enables_q[4];
    logic [3:0] in_range_q, nonempty_q;
    wire [24:0] line = line_q[get];
    wire [6:0] id = id_q[get];
    wire [255:0] payload = payload_q[get];
    wire [31:0] enables = enables_q[get];
    wire in_range = in_range_q[get];
    logic [B-1:0] head,tail,issued,returned;
    logic [B:0] used;
    logic [DEPTH-1:0] finished;
    logic [1:0] status[DEPTH];
    logic [6:0] ids[DEPTH];
    logic [B-1:0] return_slot[DEPTH];
    wire [255:0] expected_line;
    wire [31:0] expected_mask;
    wire [B-1:0] capture=return_slot[returned];
    logic normal_read, normal_ready, normal_return, idle_read, take, checked;
    logic window_arready, window_rvalid, native_read, native_write;
    logic [MEM_ADDR_WIDTH-1:0] normal_addr;
    // Reserve a response credit at pair admission. A partial pair is the
    // only possible user of the open tail and cannot lose its credit.
    wire space = online && queued < 4 && used < (B+1)'(DEPTH) && !yield_read;
    assign awready = space && !address_full;
    assign wready = space && !data_full;
    wire accept_aw = awvalid && awready;
    wire accept_w = wvalid && wready;
    wire enqueue = (address_full || accept_aw) && (data_full || accept_w);
    always_ff @(posedge clk) begin
        if (accept_aw) begin
            for (int i=0; i<3; i++)
                matches_q[put][i] <= awaddr[29:5] == prior_aw[i];
            prior_aw[2] <= prior_aw[1];
            prior_aw[1] <= prior_aw[0];
            prior_aw[0] <= awaddr[29:5];
            line_q[put] <= awaddr[29:5];
            id_q[put] <= awid;
        end
        // While this tail has no accepted address, no response can
        // observe its range check. Freeze a partial address or full ring.
        if (!address_full && queued < 4)
            in_range_q[put] <= awaddr[4:0]==0 && awaddr>=RANGE_BASE && awaddr<=RANGE_BASE+RANGE_SIZE-32;
        // The free tail is invisible to the head. Capture it speculatively
        // so admission and WVALID do not drive 288 data and mask enables.
        // Freeze on a partial W or a full queue, including while stalled.
        if (!data_full && queued < 4) begin
            payload_q[put] <= wdata;
            enables_q[put] <= wstrb;
        end
        if (accept_w) nonempty_q[put] <= |wstrb;
    end

    // Pair order equals AW order, even for independent AW/W stalls.
    // Every skip flushes the group. Before the fourth write, the live
    // group is exactly the last 0..3 predecessors of the current head.
    // Only history entries written since reset can affect a legal issue.
    wire [2:0] predecessors = {unverified >= 3, unverified >= 2, unverified >= 1};
    wire conflict = |(matches_q[get] & predecessors);
    // NV12 writes target a slot independent of the surface being read.
    // Gather four logical writes for two vertical pairs. Never wait for
    // another input past the age limit. Once offered, only the issue
    // handshake can clear the saturated age or reduce queue occupancy.
    logic [4:0] gather_age;
    wire wait_mate=GATHER && queued!=0 && queued<4 && unverified==0 && !flushing && !(&gather_age);
    always_ff @(posedge clk or negedge reset_n)
        if (!reset_n) gather_age<=0;
        else if (queued==0 || unverified!=0 || flushing || push) gather_age<=0;
        else if (wait_mate) gather_age<=gather_age+1'b1;
    wire pair = online && queued != 0 && !wait_mate;
    wire legal = in_range && nonempty_q[get];
    wire skip = pair && !legal && unverified == 0;
    wire need_write = pair && legal && !flushing && unverified < 4 && !conflict;
    wire checking = unverified != 0 && !need_write;
    // A collision changes direction only. An outstanding check guarantees
    // a priority command, irrespective of the next line's eligibility.
    wire prefer_bank = online && (unverified != 0 || (queued != 0 && legal && !flushing && !wait_mate));
`ifndef SYNTHESIS
    always @(posedge clk) if (online) begin
        assert (prefer_bank == (need_write || checking));
        assert (queued <= 4 && unverified <= 4);
        if (pair && legal && !flushing && unverified < 4) begin
            assert (conflict == ((unverified > 0 && verify_line[0] == line) ||
                                 (unverified > 1 && verify_line[1] == line) ||
                                 (unverified > 2 && verify_line[2] == line)));
        end
    end
`endif
    wire issue = need_write && take;
    wire verify = online && checking && take;
    wire last_verify = verify && {1'b0,verify_at} + 3'd1 == unverified;
    wire push = issue || skip;
    wire pop = bvalid && bready;
    wire [24:0] command_line = checking ? verify_line[verify_at] : line;
    // A skip generates no native command. Do not let it open a hole for
    // a read to pass a complete queued write. A previously offered normal
    // command can only stall before any of these pairs was complete.
    logic normal_held, mux_ready;
    wire allow_normal = !skip || normal_held;
    assign normal_ready = allow_normal && mux_ready;
    always_ff @(posedge clk or negedge reset_n)
        if (!reset_n) normal_held <= 0;
        else if (online) normal_held <= native_read && !amm_ready && (normal_held || !checking);

    assign arready=online && window_arready;
    assign bvalid=online && used!=0 && finished[head];
    assign rvalid=online && window_rvalid;
    assign amm_read=online && native_read;
    assign amm_write=online && native_write;
    assign bresp=status[head];
    assign bid=ids[head];
    // A coordinated reset clears all local ownership. Keep the existing
    // calibrated-reset idle indication while suppressing every handshake.
    assign idle=reset_n ? online && !address_full && !data_full && !checking &&
                         used==0 && idle_read : calibrated;
    assign amm_burstcount=7'd1;
    assign amm_writedata=payload;
    assign amm_byteenable=amm_write ? enables : '1;

    hawkeye_emif_read_window #(.MEM_WIDTH(256),.MEM_ADDR_WIDTH(MEM_ADDR_WIDTH),.BANK_BASE(BANK_BASE),
        .RANGE_BASE(RANGE_BASE),.RANGE_SIZE(RANGE_SIZE),.DEPTH(READ_WINDOW)) read_path (
        .clk,.reset_n,.calibrated(online),.idle(idle_read),.arvalid,.arready(window_arready),.araddr,.arlen,.arid,
        .rvalid(window_rvalid),.rready(online && rready),.rlast,.rresp,.rid,.rdata,
        .amm_read(normal_read),.amm_address(normal_addr),
        .amm_ready(normal_ready),.amm_readdatavalid(normal_return),.amm_readdata);
    hawkeye_emif_command_mux #(.ADDRESS_WIDTH(MEM_ADDR_WIDTH), .REGISTER_QUEUE_GUARDS(1'b1)) native_port (
        .clk,.reset_n,.read_valid(normal_read && allow_normal),.read_ready(mux_ready),.read_address(normal_addr),
        .read_returned(normal_return),.priority_valid(prefer_bank),.priority_ready(take),
        .priority_write(need_write),.priority_address(command_line),.priority_returned(checked),
        .amm_read(native_read),.amm_write(native_write),.amm_address,.amm_ready(online && amm_ready),
        .amm_readdatavalid(online && amm_readdatavalid));

    logic captured, compare;
    logic [B-1:0] captured_slot, checked_slot;
    logic [31:0] differences;
    (* preserve, dont_retime *) logic [255:0] readback_data;

    // The native port issues exactly one verification read per accepted
    // write, in order. Skips occupy an AXI response slot only. Store by
    // verification sequence so the return counter can drive RAM directly.
    // A returning live entry still owns its AXI slot, so issue cannot
    // overwrite it. Ignore speculative read data unless captured is set.
    for (genvar k=0; k<8; k++) begin : compare_words
        (* ramstyle = "M20K, no_rw_check" *) logic [35:0] words[0:DEPTH-1];
        logic [35:0] result;
        always_ff @(posedge clk) begin
            if (issue)
                words[issued] <= {enables[4*k+:4],payload[32*k+:32]};
            result <= words[returned];
        end
        assign expected_line[32*k+:32] = result[31:0];
        assign expected_mask[4*k+:4] = result[35:32];
    end

    // Stage the native payload before the indexed comparison. The return
    // token and slot travel with it, including on back-to-back native beats.
    always_ff @(posedge clk)
        if (online) readback_data <= amm_readdata;

    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            address_full<=0; data_full<=0; flushing<=0; yield_read<=0;
            put<=0; get<=0; queued<=0; unverified<=0; verify_at<=0; read_left<=0;
            head<=0; tail<=0; used<=0; issued<=0; returned<=0;
            finished<=0; captured<=0; compare<=0;
        end else if (online) begin
            if (enqueue) begin
                address_full<=0; data_full<=0;
                put<=put+1'b1;
            end else begin
                if (accept_aw) address_full<=1;
                if (accept_w) data_full<=1;
            end
            if (push) get<=get+1'b1;
            case ({enqueue,push})
                2'b10: queued<=queued+1'b1;
                2'b01: queued<=queued-1'b1;
                default: ;
            endcase
            // Stop taking new pairs when a normal read is waiting at a
            // group boundary. Drain accepted pairs before yielding. A
            // native read already held by the mux retains its grant.
            // Stop filling early if normal reads wait. At three reserved
            // lines a fourth pair may still enter on this clock. Yield up
            // to three normal reads, then reopen the write queue. A fourth
            // read can overlap the first new pair. End on a read bubble.
            if (!normal_read) yield_read<=0;
            else if (yield_read && normal_ready) begin
                if (read_left==0) yield_read<=0;
                else read_left<=read_left-1'b1;
            end else if (checking || skip || ({1'b0,queued} + {1'b0,unverified}) >= (GATHER ? 4'd4 : 4'd3)) begin
                yield_read<=1;
                read_left<=2;
            end
            if (issue) begin
                verify_line[unverified[1:0]]<=line;
                unverified<=unverified+1'b1;
                return_slot[issued]<=tail;
                issued<=issued+1'b1;
            end
            if (checking) flushing<=1;
            if (last_verify) begin
                flushing<=0; unverified<=0; verify_at<=0;
            end else if (verify) verify_at<=verify_at+1'b1;
            if (push) begin
                ids[tail]<=id;
                status[tail]<=in_range ? 2'b00 : 2'b11;
                finished[tail]<=skip;
                tail<=tail+1'b1;
            end
            if (pop) begin
                finished[head]<=0;
                head<=head+1'b1;
            end
            case ({enqueue,pop})
                2'b10: used<=used+1'b1;
                2'b01: used<=used-1'b1;
                default: ;
            endcase
            captured<=checked;
            compare<=captured;
            if (checked) begin
                returned<=returned+1'b1;
                captured_slot<=capture;
            end
            if (captured) begin
                checked_slot<=captured_slot;
                for(int j=0;j<32;j++)
                    differences[j]<=expected_mask[j] &&
                        expected_line[8*j+:8]!=readback_data[8*j+:8];
            end
            if (compare) begin
                finished[checked_slot]<=1;
                status[checked_slot]<=|differences ? 2'b10 : 2'b00;
            end
        end
    end
endmodule
