// Common-clock adapter for uhd_transcode's eight planar bytes per pixel beat.
// BASE0/BASE1 reserve disjoint aligned apertures. FRAME_BYTES may have an
// incomplete final AXI beat (at a eight-byte planar word boundary).
module uhd_surface_axi #(
    parameter int FRAME_BYTES=3840*2160*3/2, PLANAR_BYTES=8,
    parameter logic [32:0] BASE0=33'h100000000, BASE1=33'h101000000
) (
    input logic clk, rst, flush, memory_ready, au_start,
    input logic [23:0] decoded_addr, input logic [8*PLANAR_BYTES-1:0] decoded_pixels,
    input logic external_ref_ready, external_write_valid,
    output logic external_ref_valid, external_write_ready,
    output logic [8*PLANAR_BYTES-1:0] external_ref_sample,
    input logic codec_done_valid, input logic [7:0] codec_status,
    output logic codec_done_ready, codec_reset, session_active,
    output logic done_valid, input logic done_ready, output logic [7:0] status,
    output logic reference_valid, committed_bank, recovery_required, bus_idle,
    output logic [31:0] writes_accepted, reads_returned, writes_retired, commits,
    output logic arvalid, input logic arready, output logic [32:0] araddr,
    output logic [7:0] arlen,
    input logic rvalid, rlast, output logic rready, input logic [1:0] rresp,
    input logic [6:0] rid, input logic [255:0] rdata,
    output logic awvalid, input logic awready, output logic [32:0] awaddr,
    output logic wvalid, input logic wready, output logic [255:0] wdata,
    output logic [31:0] wstrb, input logic bvalid, output logic bready,
    input logic [1:0] bresp, input logic [6:0] bid
);
    localparam int WORDS=FRAME_BYTES/PLANAR_BYTES, LINES=(FRAME_BYTES+31)/32;
    localparam int LANES=32/PLANAR_BYTES, LANE_BITS=$clog2(LANES), WORD_BITS=8*PLANAR_BYTES;
    localparam logic [LANE_BITS-1:0] LAST_LANE=LANE_BITS'(LANES-1);
    localparam logic [31:0] TAIL_MASK=32'hffffffff>>((32-(FRAME_BYTES%32))%32);
    localparam int COUNT_BITS=$clog2(WORDS+1);
    localparam int LINE_BITS=$clog2(LINES+1);
    localparam logic [33:0] FOOTPRINT=34'(LINES)*34'd32;
    initial begin
        if(!(PLANAR_BYTES inside {8,16}) || FRAME_BYTES<PLANAR_BYTES || FRAME_BYTES%PLANAR_BYTES!=0 || FRAME_BYTES>(1<<24) ||
           BASE0[4:0]!=0 || BASE1[4:0]!=0 ||
           34'(BASE0)+FOOTPRINT>(34'd1<<33) || 34'(BASE1)+FOOTPRINT>(34'd1<<33) ||
           !(34'(BASE0)+FOOTPRINT<=34'(BASE1) || 34'(BASE1)+FOOTPRINT<=34'(BASE0)))
            $error("invalid UHD surface aperture");
    end
    typedef enum logic [1:0] {RUN,REPORT,HALT,FLUSH_DRAIN} frame_state_t;
    frame_state_t fs;
    logic sticky_fault, report_fatal, started, using_ref;
    logic [COUNT_BITS-1:0] word_count,ref_count;
    logic [LINE_BITS-1:0] write_line,fetch_line;
    logic [255:0] gathered, ref_fifo[16];
    logic line_full, write_sending, aw_sent, w_sent;
    localparam int WRITE_CREDITS = 16;
    logic [$clog2(WRITE_CREDITS+1)-1:0] pending_b;
    logic [2:0] pending_r;
    logic [4:0] pending_read_beats;
    logic read_sending;
    logic [1:0] read_request_head, read_request_tail;
    logic [2:0] read_burst_remaining[4], held_read_beats;
    logic [3:0] read_ptr, fill_ptr;
    logic [4:0] occupancy;
    wire [LANE_BITS-1:0] lane=LANE_BITS'(word_count);
    wire [LANE_BITS-1:0] ref_lane=LANE_BITS'(ref_count);
    wire [32:0] ref_base=committed_bank ? BASE1 : BASE0;
    wire [32:0] candidate_base=committed_bank ? BASE0 : BASE1;
    assign bus_idle=!write_sending && pending_b==0 && !read_sending && pending_r==0;
    assign session_active=!rst && !flush && fs==RUN && !sticky_fault && memory_ready;
    assign codec_reset=rst || flush || fs==FLUSH_DRAIN || fs==HALT || sticky_fault;
    assign recovery_required=sticky_fault || fs==HALT;
    assign done_valid=!rst && !flush && fs==REPORT;
    assign codec_done_ready=done_valid && done_ready && !sticky_fault;
    // Reserve one ordered B slot before presenting either AW or W.
    // Retain an active pair during flush, even if just one channel handshook.
    wire take_line=session_active && !write_sending && line_full &&
                   (pending_b < $bits(pending_b)'(WRITE_CREDITS) || write_retired) && !write_fault;
    assign external_write_ready=session_active && !codec_done_valid && (!line_full || take_line);
    assign external_ref_valid=session_active && !codec_done_valid && occupancy!=0;
    assign external_ref_sample=ref_fifo[read_ptr][ref_lane*WORD_BITS+:WORD_BITS];
    wire write_fire=external_write_valid && external_write_ready;
    wire ref_fire=external_ref_ready && external_ref_valid;
    wire valid_offset=24'(word_count*PLANAR_BYTES)==decoded_addr && word_count<COUNT_BITS'(WORDS);
    wire pop=ref_fire && (ref_lane==LAST_LANE || ref_count==COUNT_BITS'(WORDS-1));
    wire [2:0] read_head_beats=read_burst_remaining[read_request_head];
    wire push=read_beat && read_head_beats!=0 && !read_fault && session_active && !codec_done_valid;
    // Reserve a destination FIFO slot for every expected beat. R data may
    // reach the codec as it arrives, before the rest of its burst completes.
    wire [32:0] next_read_addr=ref_base+{28'(fetch_line),5'b0};
    wire [LINE_BITS-1:0] lines_left=LINE_BITS'(LINES)-fetch_line;
    wire [7:0] page_lines_left=8'd128-{1'b0,next_read_addr[11:5]};
    wire [2:0] frame_burst=lines_left<4 ? 3'(lines_left) : 3'd4;
    wire [2:0] next_read_beats=page_lines_left<{5'b0,frame_burst} ? page_lines_left[2:0] : frame_burst;
    wire [5:0] next_read_reservation={1'b0,occupancy}+{1'b0,pending_read_beats}+{3'b0,next_read_beats};
    wire take_read=session_active && !codec_done_valid && reference_valid && using_ref &&
                   !read_sending && pending_r<4 && (next_read_reservation<=16 ||
                   (pop && next_read_reservation==17)) && next_read_beats!=0 && !read_fault;
    wire frame_clear=flush || fs==FLUSH_DRAIN || (done_valid && done_ready);
    assign awvalid=write_sending && !aw_sent;
    assign wvalid=write_sending && !w_sent;
    assign bready=pending_b!=0;
    assign arvalid=read_sending;
    assign rready=pending_r!=0;
    wire write_accepted=write_sending && (aw_sent || awready) && (w_sent || wready);
    wire write_retired=bready && bvalid;
    wire write_fault=write_retired && (bresp!=0 || bid!=0);
    wire read_accepted=arvalid && arready;
    wire read_beat=rvalid && rready;
    wire read_retired=read_beat && rlast;
    wire read_fault=read_beat && read_head_beats!=0 && (rlast!=(read_head_beats==1) || rresp!=0 || rid!=0);
    // A premature RLAST returns the unused FIFO reservation. With late
    // RLAST, release the expected beats and keep draining that descriptor.
    wire [2:0] read_credit_released=!read_beat ? 3'd0 :
                                    rlast ? read_head_beats : {2'b0,read_head_beats!=0};
    wire bad_pair=(ref_fire && !write_fire) || (using_ref && write_fire && !ref_fire);
    wire missing_ref=session_active && external_ref_ready && !reference_valid;
    wire bad_address=write_fire && !valid_offset;
    wire new_fault=fs==RUN && !flush && !sticky_fault && (read_fault || write_fault || missing_ref ||
                     bad_address || bad_pair || (started && !memory_ready));
    wire candidate_complete=word_count==COUNT_BITS'(WORDS) &&
                            (!using_ref || ref_count==COUNT_BITS'(WORDS));

    always_ff @(posedge clk) begin
        if(rst) begin
            fs<=FLUSH_DRAIN; sticky_fault<=0; report_fatal<=0; status<=0;
            committed_bank<=0; reference_valid<=0; commits<=0; started<=0;
        end else if(flush) begin
            fs<=FLUSH_DRAIN; sticky_fault<=0; reference_valid<=0; committed_bank<=0; started<=0;
        end else case(fs)
            FLUSH_DRAIN: if(bus_idle && memory_ready) begin fs<=RUN; sticky_fault<=0; end
            RUN: begin
                if(au_start || write_fire) started<=1;
                if(new_fault) sticky_fault<=1;
                if(bus_idle && !new_fault && (sticky_fault || (codec_done_valid && !line_full))) begin
                    if(sticky_fault || (codec_status==0 && !candidate_complete)) begin
                        status<=8'hf2; report_fatal<=1; sticky_fault<=1;
                    end else begin
                        status<=codec_status;
                        report_fatal<=codec_status!=0 && (word_count!=0 || codec_status>=8'hf0);
                    end
                    fs<=REPORT;
                end
            end
            REPORT: if(done_ready) begin
                if(status==0) begin
                    committed_bank<=!committed_bank; reference_valid<=1; commits<=commits+1'b1;
                end
                fs<=report_fatal ? HALT : RUN; started<=0;
            end
            default: ;
        endcase
    end

    always_ff @(posedge clk) begin
        if(rst) begin
            write_sending<=0; pending_b<=0; aw_sent<=0; w_sent<=0;
            line_full<=0; word_count<=0; write_line<=0;
            writes_accepted<=0; writes_retired<=0;
        end else begin
            if(frame_clear) begin word_count<=0; line_full<=0; write_line<=0; end
            else begin
                if(take_line) line_full<=0;
                if(write_fire && valid_offset) begin
                    gathered[lane*WORD_BITS+:WORD_BITS]<=decoded_pixels;
                    word_count<=word_count+1'b1;
                    if(lane==LAST_LANE || word_count==COUNT_BITS'(WORDS-1)) line_full<=1;
                end
            end
            if(take_line) begin
                awaddr<=candidate_base+{28'(write_line),5'b0};
                wdata<=gathered;
                wstrb<=write_line==LINE_BITS'(LINES-1) ? TAIL_MASK : '1;
                write_line<=write_line+1'b1;
                aw_sent<=0; w_sent<=0; write_sending<=1;
            end else if(write_sending) begin
                if(awready) aw_sent<=1;
                if(wready) w_sent<=1;
                if(write_accepted) write_sending<=0;
            end
            if(write_accepted) writes_accepted<=writes_accepted+1'b1;
            if(write_retired) writes_retired<=writes_retired+1'b1;
            case({write_accepted,write_retired})
                2'b10: pending_b<=pending_b+1'b1;
                2'b01: pending_b<=pending_b-1'b1;
                default: ;
            endcase
        end
    end

    always_ff @(posedge clk) begin
        if(rst) begin
            read_sending<=0; pending_r<=0; pending_read_beats<=0;
            read_request_head<=0; read_request_tail<=0;
            using_ref<=0; ref_count<=0; fetch_line<=0; occupancy<=0;
            fill_ptr<=0; read_ptr<=0; reads_returned<=0;
        end else begin
            if(frame_clear) begin
                using_ref<=0; ref_count<=0; fetch_line<=0; occupancy<=0; fill_ptr<=0; read_ptr<=0;
            end else begin
                if(session_active && external_ref_ready) using_ref<=1;
                if(ref_fire) ref_count<=ref_count+1'b1;
                if(pop) read_ptr<=read_ptr+1'b1;
                if(push) begin ref_fifo[fill_ptr]<=rdata; fill_ptr<=fill_ptr+1'b1; end
                case({push,pop})
                    2'b10: occupancy<=occupancy+1'b1;
                    2'b01: occupancy<=occupancy-1'b1;
                    default: ;
                endcase
                if(take_read) fetch_line<=fetch_line+LINE_BITS'(next_read_beats);
            end
            if(take_read) begin
                araddr<=next_read_addr; arlen<={5'b0,next_read_beats}-1'b1;
                held_read_beats<=next_read_beats; read_sending<=1;
            end else if(read_accepted) begin
                read_sending<=0;
                read_burst_remaining[read_request_tail]<=held_read_beats;
                read_request_tail<=read_request_tail+1'b1;
            end
            if(read_retired) read_request_head<=read_request_head+1'b1;
            else if(read_beat && read_head_beats!=0)
                read_burst_remaining[read_request_head]<=read_head_beats-1'b1;
            if(read_beat && read_head_beats!=0) reads_returned<=reads_returned+1'b1;
            pending_read_beats<=pending_read_beats+(read_accepted ? 5'(held_read_beats) : 5'd0)-
                                5'(read_credit_released);
            case({read_accepted,read_retired})
                2'b10: pending_r<=pending_r+1'b1;
                2'b01: pending_r<=pending_r-1'b1;
                default: ;
            endcase
        end
    end
endmodule
