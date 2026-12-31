// One logical 32-byte stream per codec lane. Private 1080p NV12 columns
// advance by 60 words per row. Place a vertical pair in one 64-byte word.
// Slot and engine bits retain their original meaning in byte addresses.
package scratch38_pkg;
    typedef struct packed {
        logic write;
        logic [25:0] address;
        logic [63:0] be;
        logic [511:0] data;
    } command_t;
    typedef struct packed {
        logic two, upper;
        command_t cmd;
    } offer_t;
    function automatic logic private_line(input logic [63:0] addr,input logic lane);
        return addr[63:27]==0 && addr[26]==lane && addr[4:0]==0 &&
               (addr[25:22]==2 || addr[25:22]==3 || addr[25:22]==9) && addr[21:5]<97200;
    endfunction
    function automatic logic [26:0] mapped(input logic [24:0] line);
        logic [16:0] word_idx;
        logic [10:0] row;
        logic [16:0] compact;
        word_idx = line[16:0];
        // Exact floor(word_idx/60) through the last legal line, 97199.
        row = 11'((35'(word_idx)*35'd139811) >> 23);
        compact = word_idx - 17'd60 * ((17'(row)+17'd1)>>1);
        return {5'b0,line[21:17],compact[15:0],row[0]};
    endfunction
endpackage

// Preserve the input order of reads (including the verification ledger) and
// writes separately. Before moving a write ahead of any earlier read of that
// physical line, force an epoch boundary. Byte lanes cannot bypass the guard.
module scratch50_epochs import scratch38_pkg::*; #(
    parameter int W=3,R=4, MAX_AGE=24, READ_AGE=8
) (
    input logic clk,reset_n,enabled,
    input command_t source,input logic valid,output logic accept,
    output command_t command,output logic pending,input logic grant,output logic idle
);
    localparam int AGE=$clog2(MAX_AGE+1);
    initial begin
        if (W<1 || R<1 || W>5 || R>5 || READ_AGE<1 || MAX_AGE<READ_AGE || MAX_AGE>127)
            $fatal(1,"bad epoch limits");
    end
    // Capture a full command before the dependency check. The direction,
    // address, partial mask and write data stay together through a collision.
    logic hold;
    command_t held;
    logic [W:0] wput,wstop,wget;
    logic [R:0] rput,rstop,rget;
    logic [601:0] writes[1<<W];
    logic [25:0] reads[1<<R];
    logic [AGE-1:0] age;
    logic [63:0] seen;
    // A hash alias can only force an early boundary. Keeping both halves
    // of a 64-byte line together protects a masked write and its readback.
    wire [5:0] key=held.address[5:0]^held.address[11:6]^held.address[17:12]^
                   {held.address[20:18],3'b000};
    wire collision=held.write && seen[key];
    wire wfull=wput=={~wget[W],wget[W-1:0]};
    wire rfull=rput=={~rget[R],rget[R-1:0]};
    wire blocked=hold && (collision || (held.write ? wfull : rfull));
    wire append=enabled && hold && !blocked;
    wire add_write=append && held.write, add_read=append && !held.write;
    assign accept=enabled && !blocked;
    // Each boundary snapshots the *previously* accepted prefix. Any command
    // appended on that same clock enters the next group, never the old one.
    wire have_w=wget!=wstop,have_r=rget!=rstop;
    wire open_w=wput!=wstop,open_r=rput!=rstop;
    wire open_group=open_w || open_r;
    wire timeout=age>=AGE'(MAX_AGE) || (!open_w && age>=AGE'(READ_AGE));
    wire seal=enabled && open_group && !have_w && !have_r &&
              (blocked || wfull || rfull || timeout);
    // A registered launch decouples the wide data RAM from the async FIFO.
    // Its last command may stay blocked while the next group is sealed.
    logic launch;
    wire load=enabled && (!launch || grant);
    wire pop_w=load && have_w;
    wire pop_r=load && !have_w && have_r;
    assign pending=enabled && launch;
    assign idle=!hold && !launch && wput==wget && rput==rget;
    always_ff @(posedge clk) begin
        if (accept && valid) held<=source;
        if (add_write) writes[wput[W-1:0]]<={held.address,held.be,held.data};
        if (add_read) reads[rput[R-1:0]]<=held.address;
        if (pop_w) command<={1'b1,writes[wget[W-1:0]]};
        if (pop_r) command<={1'b0,reads[rget[R-1:0]],64'hffff_ffff_ffff_ffff,512'b0};
    end
    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            wput<=0; wget<=0; wstop<=0; rput<=0; rget<=0; rstop<=0;
            hold<=0; launch<=0; seen<=0; age<=0;
        end else if (enabled) begin
            if (accept) hold<=valid;
            if (load) launch<=have_w || have_r;
            if (add_write) wput<=wput+1'b1;
            if (add_read) rput<=rput+1'b1;
            if (pop_w) wget<=wget+1'b1;
            if (pop_r) rget<=rget+1'b1;
            if (seal) begin
                wstop<=wput;
                rstop<=rput;
            end
            if (seal || add_read)
                seen<=(seal ? 64'b0 : seen) | (add_read ? (64'b1<<key) : 64'b0);
            if (seal || !open_group) age<=0;
            else if (age<AGE'(MAX_AGE)) age<=age+1'b1;
        end
    end
`ifndef SYNTHESIS
    always @(posedge clk) if (reset_n && enabled) begin
        assert ((wput-wget)<=(W+1)'(1<<W) && (rput-rget)<=(R+1)'(1<<R));
        assert ((wstop-wget)<=(wput-wget) && (rstop-rget)<=(rput-rget));
        assert (!(add_write && collision));
        if (add_read) assert (held.be=='1);
        if (idle) assert (!open_group && !have_w && !have_r);
    end
`endif
endmodule

// Both sides of this two-place buffer have local flow control. The payload
// registers do not depend on upstream valid or a cross-lane handshake.
module scratch67_link #(parameter int WIDTH=1) (
    input logic clk,reset_n,
    input logic push, input logic [WIDTH-1:0] payload, output logic space,
    output logic valid, output logic [WIDTH-1:0] value, input logic take
);
    logic full, extra;
    logic [WIDTH-1:0] spill;
    wire advance=!full || take;
    assign space=reset_n && !extra;
    assign valid=reset_n && full;
    always_ff @(posedge clk) begin
        if (advance) value<=extra ? spill : payload;
        if (!extra) spill<=payload;
    end
    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin full<=0; extra<=0; end
        else if (advance) begin full<=extra || push; extra<=0; end
        else if (!extra) extra<=push;
    end
`ifndef SYNTHESIS
    always @(posedge clk) if (reset_n) begin
        assert (!extra || full);
        assert (!(extra && space));
    end
`endif
endmodule

// Trial 46. Two elastic boundaries precede the original pair accumulator.
// For word i=8*y+4*p+k, y=15*q+r. Since 16=1 mod 15, r is the sum of
// the four hex digits of y, reduced mod 15. upper=(r+p)>=8. The compact
// address is 4*(y+r+p-15*upper)+k. Signed displacement is in [-7,+7].
// No grant, FIFO readiness or HMC signal participates in ingress ready.
// Capture the incoming 314-bit command in the free slot every cycle.
// The mapper's late take decision selects one registered head bit.
// It never gates either wide data bank.
module scratch111_command #(parameter int WIDTH=314) (
    input logic clk,reset_n,
    input logic push, input logic [WIDTH-1:0] payload, output logic space,
    output logic valid, output logic [WIDTH-1:0] value, input logic take
);
    logic full, extra, parked;
    logic [WIDTH-1:0] latest, saved;
    wire advance = !full || take;
    assign space = reset_n && !extra;
    assign valid = reset_n && full;
    assign value = parked ? saved : latest;

    always_ff @(posedge clk) begin
        if (!extra) latest <= payload;
        if (!parked) saved <= latest;
    end
    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            full <= 0;
            extra <= 0;
            parked <= 0;
        end else begin
            parked <= !advance;
            if (advance) begin
                full <= extra || push;
                extra <= 0;
            end else if (!extra)
                extra <= push;
        end
    end
`ifndef SYNTHESIS
    always @(posedge clk) if (reset_n) begin
        assert (!extra || (full && parked));
        assert (!parked || full);
    end
`endif
endmodule

module scratch46_mapper (
    input logic clk, reset_n, src_valid, src_write,
    input logic [24:0] src_line, input logic [255:0] src_data,
    input logic [31:0] src_be,
    output logic src_ready, idle,
    output logic dst_valid, dst_write,
    output logic [26:0] dst_loc, output logic [255:0] dst_data,
    output logic [31:0] dst_be, input logic dst_ready
);
    typedef struct packed {
        logic [4:0] key;
        logic [13:0] y;
        logic [1:0] lo;
        logic write;
        logic [255:0] data;
        logic [31:0] be;
    } entry_t;
    entry_t head, tail;
    (* preserve, dont_retime *) logic [4:0] s0, s1, displacement;
    logic phase, occupied, available;
    wire advance=!available || dst_ready;
    assign src_ready=reset_n && (!occupied || advance);
    assign dst_valid=reset_n && available;
    assign idle=!occupied && !available;

    // The selector is independent of ownership and payload. The two
    // 5-bit sums range from 0..30 and 0..18. Enumerate all 49 legal sums.
    function automatic logic [4:0] adjust(input logic [5:0] sum, input logic p);
        case (sum)
            0, 15, 30, 45:    adjust=p ? 5'h01 : 5'h00;
            1, 16, 31, 46:    adjust=p ? 5'h02 : 5'h01;
            2, 17, 32, 47:    adjust=p ? 5'h03 : 5'h02;
            3, 18, 33, 48:    adjust=p ? 5'h04 : 5'h03;
            4, 19, 34:        adjust=p ? 5'h05 : 5'h04;
            5, 20, 35:        adjust=p ? 5'h06 : 5'h05;
            6, 21, 36:        adjust=p ? 5'h07 : 5'h06;
            7, 22, 37:        adjust=p ? 5'h19 : 5'h07;
            8, 23, 38:        adjust=p ? 5'h1a : 5'h19;
            9, 24, 39:        adjust=p ? 5'h1b : 5'h1a;
            10, 25, 40:       adjust=p ? 5'h1c : 5'h1b;
            11, 26, 41:       adjust=p ? 5'h1d : 5'h1c;
            12, 27, 42:       adjust=p ? 5'h1e : 5'h1d;
            13, 28, 43:       adjust=p ? 5'h1f : 5'h1e;
            14, 29, 44:       adjust=p ? 5'h10 : 5'h1f;
            default: adjust='0;
        endcase
    endfunction

    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin occupied<=0; available<=0; end
        else begin
            if (src_ready) occupied<=src_valid;
            if (advance) available<=occupied;
        end
    end
    // Keep resets off payload and address registers. Only occupancy
    // publishes them, and both occupancy bits clear together on reset.
    always_ff @(posedge clk) begin
        if (src_ready) begin
            head<={src_line[21:17],src_line[16:3],src_line[1:0],src_write,src_data,src_be};
            s0<={1'b0,src_line[6:3]}+{1'b0,src_line[10:7]};
            s1<={1'b0,src_line[14:11]}+{3'b000,src_line[16:15]};
            phase<=src_line[2];
        end
        if (advance) begin
            tail<=head;
            displacement<=adjust({1'b0,s0}+{1'b0,s1},phase);
        end
    end
    wire [13:0] shifted=tail.y+{{10{displacement[3]}},displacement[3:0]};
    assign dst_loc={5'b0,tail.key,shifted,tail.lo,displacement[4]};
    assign dst_data=tail.data;
    assign dst_be=tail.be;
    assign dst_write=tail.write;
endmodule

module scratch38_pack import scratch38_pkg::*; (
    input logic clk, reset_n, pack_enable,
    input logic rd, wr, input logic [24:0] line,
    input logic [255:0] data, input logic [31:0] be,
    output logic ready, idle,
    output logic valid, input logic take, output offer_t offer
);
    // Buffer the oldest two commands. Never wait indefinitely for a mate.
    // A timeout freezes the first offer even if another arrives while stalled.
    logic first, second, sealed;
    logic [1:0] age;
    logic [26:0] old_loc, new_loc;
    logic old_write, new_write;
    logic [255:0] old_data, new_data;
    logic [31:0] old_be, new_be;
    logic joinable;
    wire merge=second && joinable;
    wire in_valid, in_write, map_idle;
    wire [26:0] mapped_loc;
    wire [255:0] in_data;
    wire [31:0] in_be;
    wire accept=reset_n && !second;
    scratch46_mapper mapped_command (
        .clk,.reset_n,.src_valid(rd || wr),.src_write(wr),.src_line(line),
        .src_data(data),.src_be(be),.src_ready(ready),.idle(map_idle),
        .dst_valid(in_valid),.dst_write(in_write),.dst_loc(mapped_loc),
        .dst_data(in_data),.dst_be(in_be),.dst_ready(accept));
    wire emit=valid && take;
    // Keep the wide ingress path independent of the live grant.
    assign valid=reset_n && first && (second || sealed);
    assign idle=!first && map_idle;
    always_comb begin
        offer.two=merge;
        offer.upper=old_loc[0];
        offer.cmd.write=old_write;
        offer.cmd.address=old_loc[26:1];
        offer.cmd.data=old_loc[0] ? {old_data,new_data} : {new_data,old_data};
        offer.cmd.be=!old_write ? '1 : old_loc[0] ? {old_be,merge ? new_be : 32'b0} :
                                                     {merge ? new_be : 32'b0,old_be};
        if (!merge) offer.cmd.data={old_data,old_data};
    end
    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) age<=0;
        else if (!first || emit) age<=0;
        else if (!(&age)) age<=age+1'b1;
    end
    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            first<=0; second<=0; sealed<=0;
        end else begin
            if (emit) begin
                first <= (second && !merge) || (accept && in_valid);
                second <= 0;
                sealed <= 0;
            end else if (accept && in_valid) begin
                first <= 1;
                second <= first;
            end else if (first && !second && (&age))
                sealed <= 1;
        end
    end
    always_ff @(posedge clk) begin
        if (emit && second && !merge) begin
            old_loc<=new_loc; old_write<=new_write; old_be<=new_be; old_data<=new_data;
        end else if (accept && in_valid && (!first || emit)) begin
            old_loc<=mapped_loc; old_write<=in_write; old_be<=in_be; old_data<=in_data;
        end
        if (accept && in_valid && first && !emit) begin
            joinable<=pack_enable && !sealed && old_write==in_write &&
                      old_loc[26:1]==mapped_loc[26:1] && old_loc[0]!=mapped_loc[0];
            new_loc<=mapped_loc; new_write<=in_write; new_be<=in_be; new_data<=in_data;
        end
    end
endmodule

// Both AXI owners remain on their original Bank A clock. Only ordered HMC
// commands and return data cross. The M6 stream banks retain
// independent masked readback, ID tracking and AXI retirement per lane.
module scratch38_bank import hawkeye_mem_pkg::*; import scratch38_pkg::*; (
    input logic a_clk, b_clk, a_reset_n, b_reset_n, b_ready, pack_enable,
    input mem_request_t req[2], output mem_response_t rsp[2],
    output logic ready, idle, fault,
    output logic amm_read, amm_write, output logic [25:0] amm_address,
    output logic [63:0] amm_byteenable, output logic [511:0] amm_writedata,
    output logic [6:0] amm_burstcount, input logic amm_ready, amm_readdatavalid,
    input logic [511:0] amm_readdata
);
    wire coordinated = a_reset_n && b_reset_n;
    // A reset of either side asynchronously invalidates both FIFOs.
    // Explicit zero initialization also keeps the first modeled clock in reset.
    (* preserve,dont_retime,ASYNC_REG="TRUE" *) logic [1:0] a_release=0, b_release=0;
    always_ff @(posedge a_clk or negedge coordinated)
        if (!coordinated) a_release<=0; else a_release<={a_release[0],1'b1};
    always_ff @(posedge b_clk or negedge coordinated)
        if (!coordinated) b_release<=0; else b_release<={b_release[0],1'b1};
    wire a_rst=!a_release[1], b_rst=!b_release[1];
    wire b_live, b_started, b_online;
    logic overflow;
    wire b_healthy=coordinated && b_ready && !overflow;
    p4_bank_a_endpoint b_guard(.clk(b_clk),.healthy(b_healthy),.live(b_live),.armed(b_started));
    p4_bank_a_peer b_local(.clk(b_clk),.peer_live(b_live),.ready(b_online));
    p4_bank_a_peer b_to_a(.clk(a_clk),.peer_live(b_live),.ready(ready));

    logic [1:0] bank_idle, bank_fault, pack_idle, pending, grant, bad;
    offer_t offer[2];
    logic [1:0] return_valid;
    logic [255:0] return_data;
    for (genvar i=0;i<2;i++) begin : engines
        wire read, write, accept;
        wire [24:0] line;
        wire [255:0] payload;
        wire [31:0] enables;
        wire [6:0] burst;
        mem_request_t staged;
        mem_response_t response;
        wire aw_space,w_space,ar_space;
        wire open=ready && !fault;
        // Validate the registered address before it can reach the bridge.
        // The sticky fault also covers an invalid offer behind a prior beat.
        wire legal_ar=private_line(staged.araddr,i[0]) && staged.arlen==0;
        wire legal_aw=private_line(staged.awaddr,i[0]);
        assign rsp[i].awready=aw_space && open;
        assign rsp[i].arready=ar_space && open;
        assign rsp[i].wready=w_space && open;
        scratch67_link #(.WIDTH(71)) aw_cut (
            .clk(a_clk),.reset_n(!a_rst),.push(req[i].awvalid && open),
            .payload({req[i].awaddr,req[i].awid}),.space(aw_space),
            .valid(staged.awvalid),.value({staged.awaddr,staged.awid}),.take(response.awready));
        scratch67_link #(.WIDTH(79)) ar_cut (
            .clk(a_clk),.reset_n(!a_rst),.push(req[i].arvalid && open),
            .payload({req[i].araddr,req[i].arlen,req[i].arid}),.space(ar_space),
            .valid(staged.arvalid),.value({staged.araddr,staged.arlen,staged.arid}),.take(response.arready));
        scratch67_link #(.WIDTH(288)) w_cut (
            .clk(a_clk),.reset_n(!a_rst),.push(req[i].wvalid && open),
            .payload({req[i].wdata,req[i].wstrb}),.space(w_space),
            .valid(staged.wvalid),.value({staged.wdata,staged.wstrb}),.take(response.wready));
        scratch67_link #(.WIDTH(9)) b_cut (
            .clk(a_clk),.reset_n(!a_rst),.push(response.bvalid),
            .payload({response.bresp,response.bid}),.space(staged.bready),
            .valid(rsp[i].bvalid),.value({rsp[i].bresp,rsp[i].bid}),.take(req[i].bready));
        scratch67_link #(.WIDTH(266)) r_cut (
            .clk(a_clk),.reset_n(!a_rst),.push(response.rvalid),
            .payload({response.rdata,response.rlast,response.rresp,response.rid}),.space(staged.rready),
            .valid(rsp[i].rvalid),.value({rsp[i].rdata,rsp[i].rlast,rsp[i].rresp,rsp[i].rid}),.take(req[i].rready));
        always_ff @(posedge a_clk or posedge a_rst)
            if (a_rst) bad[i]<=0;
            else if ((staged.arvalid && !legal_ar) || (staged.awvalid && !legal_aw)) bad[i]<=1;
        m6_stream_bank #(.GATHER(1)) bridge (
            .clk(a_clk),.reset_n(!a_rst),.calibrated(ready),.idle(bank_idle[i]),.fault(bank_fault[i]),
            .awvalid(staged.awvalid && legal_aw),.awaddr(staged.awaddr),.awid(staged.awid),.awready(response.awready),
            .wvalid(staged.wvalid),.wdata(staged.wdata),.wstrb(staged.wstrb),.wready(response.wready),
            .bvalid(response.bvalid),.bresp(response.bresp),.bid(response.bid),.bready(staged.bready),
            .arvalid(staged.arvalid && legal_ar),.araddr(staged.araddr),.arlen(staged.arlen),
            .arid(staged.arid),.arready(response.arready),
            .rvalid(response.rvalid),.rresp(response.rresp),.rid(response.rid),.rdata(response.rdata),
            .rlast(response.rlast),.rready(staged.rready),
            .amm_read(read),.amm_write(write),.amm_ready(accept),.amm_address(line),
            .amm_writedata(payload),.amm_byteenable(enables),.amm_burstcount(burst),
            .amm_readdata(return_data),.amm_readdatavalid(return_valid[i]));
        wire mapped_read,mapped_write;
        wire [24:0] mapped_line;
        wire [255:0] mapped_data;
        wire [31:0] mapped_be;
        wire has_command,can_map,has_pair,can_pair,mapper_idle;
        offer_t local_pair;
        scratch111_command #(.WIDTH(314)) command_cut (
            .clk(a_clk),.reset_n(!a_rst),.push(read || write),.payload({write,line,payload,enables}),
            .space(accept),.take(can_map),.valid(has_command),
            .value({mapped_write,mapped_line,mapped_data,mapped_be}));
        assign mapped_read=has_command && !mapped_write;
        scratch38_pack pairer (
            .clk(a_clk),.reset_n(!a_rst),.pack_enable,.rd(mapped_read),.wr(has_command && mapped_write),
            .line(mapped_line),.data(mapped_data),.be(mapped_be),.ready(can_map),.idle(mapper_idle),
            .valid(has_pair),.take(can_pair),.offer(local_pair));
        scratch111_command #(.WIDTH($bits(offer_t))) pair_cut (
            .clk(a_clk),.reset_n(!a_rst),.push(has_pair),.payload(local_pair),
            .space(can_pair),.take(grant[i]),.valid(pending[i]),.value(offer[i]));
        assign pack_idle[i]=mapper_idle && !has_command && !pending[i] &&
                            !staged.awvalid && !staged.wvalid && !staged.arvalid &&
                            !rsp[i].bvalid && !rsp[i].rvalid;
    end

    // 96 physical reads maximum, including commands waiting in the forward
    // FIFO and a paired response with just its second half left to deliver.
    // B has no read-data ready signal. Reserve return space before enqueue.
    logic [6:0] put, get, debt;
    // The paired flag now feeds the D input of the local hold registers.
    // Keep the exact synchronous write and read-before-write semantics.
    (* ramstyle="MLAB" *) logic [2:0] route[128];
    logic prefer, locked, owner;
    wire selected=locked ? owner : pending[1] && (!pending[0] || prefer);
    wire send_valid=(|pending) && debt<96 && ready && !fault;
    wire send_ready, all_sent, have_cmd;
    wire send=send_valid && send_ready;
    assign grant={send && selected,send && !selected};
    wire take_read=send && !offer[selected].cmd.write;
    command_t cmd,scheduled;
    wire scheduled_valid, scheduled_ready, scheduled_idle;
    scratch50_epochs epochs(
        .clk(a_clk),.reset_n(!a_rst),.enabled(ready && !fault),
        .source(offer[selected].cmd),.valid(send_valid),.accept(send_ready),
        .command(scheduled),.pending(scheduled_valid),.grant(scheduled_ready),.idle(scheduled_idle));
    wire launch_ready, launch_empty, launched_clear;
    p4v2_native_stream_async_fifo #(.WIDTH($bits(command_t)),.DEPTH(16)) outgoing (
        .w_clk(a_clk),.w_reset_n(!a_rst),.w_valid(scheduled_valid),.w_ready(scheduled_ready),
        .w_data(scheduled),.w_credits(),.w_all_returned(all_sent),
        .r_clk(b_clk),.r_reset_n(!b_rst),.r_valid(have_cmd),.r_ready(launch_ready),
        .r_data(cmd),.r_available());
    // Register the final wide launch as on Bank A. A lost calibration
    // drops native strobes and pins every unreleased command until reload.
    hawkeye_emif_registered_launch #(.WIDTH(602)) b_launch (
        .clk(b_clk),.reset_n(!b_rst),.calibrated(b_online && b_live),
        .command_valid(have_cmd),.command_write(cmd.write),
        .command_payload({cmd.address,cmd.be,cmd.data}),.command_ready(launch_ready),
        .hmc_ready(amm_ready),.hmc_read(amm_read),.hmc_write(amm_write),
        .hmc_payload({amm_address,amm_byteenable,amm_writedata}),
        .empty(launch_empty),.spill_occupied());
    // Cross a registered level. A capture of a withdrawing idle level
    // cannot publish done while the read debt or verification ledger is live.
    (* preserve, dont_merge, dont_retime *) logic launch_clear_q;
    always_ff @(posedge b_clk or posedge b_rst)
        if (b_rst) launch_clear_q<=0;
        else launch_clear_q<=launch_empty && !have_cmd;
    p4_bank_a_peer b_empty(.clk(a_clk),.peer_live(launch_clear_q),.ready(launched_clear));
    assign amm_burstcount=7'd1;

    logic upper_now;
    wire have_return, return_room;
    wire [511:0] incoming_data;
    // A paired line holds the presentation stage for its second beat.
    // Use identical copies for the pointer logic and the wide data enable.
    logic [511:0] response_q;
    (* preserve,dont_retime *) logic return_lane_q, first_upper_q;
    (* preserve,dont_merge,dont_retime *) logic hold_q, data_hold_q;
    logic occupied_q;
    wire take_return=!hold_q;
    wire pop=have_return && take_return && debt!=0 && ready && !fault;
    wire deliver=occupied_q && ready && !fault;
    wire retire_line=deliver && take_return;
    // Invariant: hold = occupied && paired && !upper_now.
    // On a load, occupied' = pop, paired' = route[get][1], and upper'
    // clears on delivery. Without a load, hold persists until delivery.
    wire hold_next=take_return ? pop && route[get][1] && (deliver || !upper_now)
                               : !deliver;
    always_ff @(posedge a_clk or posedge a_rst)
        if (a_rst) begin hold_q<=0; data_hold_q<=0; end
        else begin hold_q<=hold_next; data_hold_q<=hold_next; end
    always_ff @(posedge a_clk) begin
        if (!data_hold_q) response_q<=incoming_data;
        if (take_return) begin
            return_lane_q<=route[get][2];
            first_upper_q<=route[get][0];
        end
        return_data<=(first_upper_q^upper_now) ? response_q[511:256] : response_q[255:0];
    end
    always_ff @(posedge a_clk or posedge a_rst)
        if (a_rst) begin occupied_q<=0; return_valid<=0; end
        else begin
            if (take_return) occupied_q<=pop;
            return_valid<={deliver && return_lane_q,deliver && !return_lane_q};
        end
    p4v2_native_stream_async_fifo #(.WIDTH(512),.DEPTH(128)) incoming (
        .w_clk(b_clk),.w_reset_n(!b_rst),.w_valid(amm_readdatavalid),.w_ready(return_room),
        .w_data(amm_readdata),.w_credits(),.w_all_returned(),
        .r_clk(a_clk),.r_reset_n(!a_rst),.r_valid(have_return),.r_ready(pop),
        .r_data(incoming_data),.r_available());
    always_ff @(posedge b_clk or posedge b_rst)
        if (b_rst) overflow<=0;
        else if (amm_readdatavalid && !return_room) overflow<=1;
    logic unsolicited;
    always_ff @(posedge a_clk or posedge a_rst) begin
        if (a_rst) begin
            locked<=0; owner<=0; put<=0; get<=0; debt<=0; prefer<=0; upper_now<=0; unsolicited<=0;
        end else begin
            if (have_return && debt==7'(occupied_q)) unsolicited<=1;
            locked<=send_valid && !send_ready;
            if (send_valid) owner<=selected;
            if (send) prefer<=!selected;
            if (take_read) put<=put+1'b1;
            if (pop) get<=get+1'b1;
            if (deliver) upper_now<=!take_return;
            case ({take_read,retire_line})
                2'b10: debt<=debt+1'b1;
                2'b01: debt<=debt-1'b1;
                default: ;
            endcase
        end
    end
    always_ff @(posedge a_clk)
        if (take_read) route[put]<={selected,offer[selected].two,offer[selected].upper};
    assign fault=(|bad) || (|bank_fault) || unsolicited;
    assign idle=ready && !fault && (&bank_idle) && (&pack_idle) && scheduled_idle && all_sent && launched_clear && !have_return && !occupied_q && !(|return_valid) && debt==0;
endmodule
