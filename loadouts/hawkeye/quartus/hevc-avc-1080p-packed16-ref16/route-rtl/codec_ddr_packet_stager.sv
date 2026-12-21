// A compressed descriptor borrows Bank 2B to fetch one AU, releases it
// while the codec owns its reference surfaces, and borrows it again to
// publish the encoded packet. The output range belongs to this descriptor
// until completion or cancellation and is invalid after any error.
module codec_ddr_packet_stager (
    input  logic clk, rst, flush,
    input  logic command_valid,
    output logic command_ready,
    input  logic [23:0] input_offset, output_offset,
    input  logic [16:0] input_bytes,
    output logic done_valid,
    input  logic done_ready,
    output logic [7:0] done_status,
    output logic [16:0] output_bytes,

    output logic borrow_memory,
    input  logic memory_granted,
    output bank2b_axi::request_t memory_request,
    input  bank2b_axi::response_t memory_response,

    output logic codec_s_valid, codec_s_last, codec_flush,
    output logic [7:0] codec_s_data,
    input  logic codec_s_ready,
    input  logic codec_byte_valid, codec_byte_last,
    input  logic [7:0] codec_byte_data,
    output logic codec_byte_ready,
    input  logic codec_done_valid, codec_quiet,
    input  logic [7:0] codec_status,
    output logic codec_done_ready
);
    localparam logic [32:0] SCRATCH=33'h102000000;
    localparam logic [24:0] SCRATCH_BYTES=25'h1000000;
    localparam logic [16:0] BUFFER_BYTES=17'd65536;
    localparam logic [7:0] BAD_DESCRIPTOR=8'hc0, BAD_READ=8'hc1, BAD_WRITE=8'hc2, BAD_STREAM=8'hc3;
    typedef enum logic [4:0] {IDLE, WAIT_FETCH, FETCH_ADDRESS, FETCH_DATA, FETCH_DRAIN,
                              GIVE_FETCH, LOAD_INPUT, STAGE_BYTE, SEND_INPUT, CODEC_END, CODEC_ABORT,
                              WAIT_WRITE, LOAD_OUTPUT, WRITE_BEAT, WAIT_B, GIVE_WRITE, COMPLETE} state_t;
    state_t state;
    logic canceled, seen_last, broken_stream, aw_sent, w_sent;
    logic [16:0] fetch_remaining, input_left, captured, write_remaining;
    logic [10:0] fetch_index, send_index, write_index;
    logic [4:0] send_lane, next_send_lane;
    logic [7:0] held_codec_byte;
    logic held_codec_last;
    logic [32:0] fetch_address, write_address, output_base;
    logic [255:0] input_word, output_word, output_assembly, output_with_byte;
    (* ramstyle="M20K" *) logic [255:0] input_buffer[2048], output_buffer[2048];

    wire [24:0] rounded_input=(25'(input_bytes)+25'd31)&25'h1ffffe0;
    wire [24:0] input_end=25'(input_offset)+rounded_input;
    wire [24:0] output_end=25'(output_offset)+25'(BUFFER_BYTES);
    wire ranges_ok=input_bytes!=0 && input_bytes<=BUFFER_BYTES && input_offset[4:0]==0 && output_offset[4:0]==0 &&
                   input_end<=SCRATCH_BYTES && output_end<=SCRATCH_BYTES &&
                   (input_end<=25'(output_offset) || output_end<=25'(input_offset));
    wire aborting=canceled || flush;
    wire accepting_codec=state==LOAD_INPUT || state==STAGE_BYTE || state==SEND_INPUT || state==CODEC_END;
    assign borrow_memory=state==WAIT_FETCH || state==FETCH_ADDRESS || state==FETCH_DATA || state==FETCH_DRAIN ||
                         state==WAIT_WRITE || state==LOAD_OUTPUT || state==WRITE_BEAT || state==WAIT_B;
    assign command_ready=!rst && state==IDLE && !memory_granted && codec_quiet && !flush;
    assign done_valid=state==COMPLETE && !flush;
    assign next_send_lane = send_lane + 5'd1;
    assign codec_s_data = held_codec_byte;
    assign codec_s_last = held_codec_last;
    assign codec_s_valid=state==SEND_INPUT && !aborting;
    assign codec_byte_ready=accepting_codec && !aborting;
    assign codec_done_ready=state==CODEC_END && !aborting;
    assign codec_flush=state==CODEC_ABORT || (accepting_codec && aborting) || (state==IDLE && flush);

    wire capture=codec_byte_valid && codec_byte_ready;
    wire capture_allowed=capture && !seen_last && captured<BUFFER_BYTES;
    wire closing_word=captured[4:0]==31 || codec_byte_last;
    always_comb begin
        output_with_byte=output_assembly;
        output_with_byte[8*captured[4:0]+:8]=codec_byte_data;
    end

    wire write_pair_done=(aw_sent || memory_response.awready) && (w_sent || memory_response.wready);
    always_comb begin
        memory_request='0;
        memory_request.ar.valid=state==FETCH_ADDRESS;
        memory_request.ar.addr=fetch_address;
        memory_request.ar.size=5;
        memory_request.ar.burst=1;
        memory_request.rready=state==FETCH_DATA || state==FETCH_DRAIN;
        memory_request.aw.valid=state==WRITE_BEAT && !aw_sent;
        memory_request.aw.addr=write_address;
        memory_request.aw.size=5;
        memory_request.aw.burst=1;
        memory_request.wvalid=state==WRITE_BEAT && !w_sent;
        memory_request.wlast=1;
        memory_request.wdata=output_word;
        memory_request.wstrb=write_remaining>=32 ? '1 : 32'hffff_ffff>>(6'd32-6'(write_remaining));
        memory_request.bready=state==WAIT_B;
    end

    wire good_read=memory_response.rlast && memory_response.rresp==0 && memory_response.rid==0;
    always_ff @(posedge clk) begin
        if (!rst && state==FETCH_DATA && memory_response.rvalid && good_read && !aborting)
            input_buffer[fetch_index]<=memory_response.rdata;
        if (state==LOAD_INPUT && !aborting) input_word<=input_buffer[send_index];
        if (capture_allowed && closing_word) output_buffer[captured[15:5]]<=output_with_byte;
        if (state==LOAD_OUTPUT && !aborting) output_word<=output_buffer[write_index];
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            state<=IDLE;
            canceled<=0;
            output_bytes<=0;
            done_status<=0;
        end else begin
            if (state!=IDLE && flush) canceled<=1;
            if (capture) begin
                if (capture_allowed) begin
                    captured<=captured+1'b1;
                    if (codec_byte_last) seen_last<=1;
                    output_assembly<=closing_word ? '0 : output_with_byte;
                end else broken_stream<=1;
            end

            case (state)
                IDLE: if (command_valid && command_ready) begin
                    canceled<=0;
                    output_bytes<=0;
                    done_status<=ranges_ok ? 8'd0 : BAD_DESCRIPTOR;
                    if (ranges_ok) begin
                        fetch_address<=SCRATCH+33'(input_offset);
                        output_base<=SCRATCH+33'(output_offset);
                        fetch_remaining<=input_bytes;
                        input_left<=input_bytes;
                        fetch_index<=0;
                        send_index<=0;
                        send_lane<=0;
                        captured<=0;
                        seen_last<=0;
                        broken_stream<=0;
                        output_assembly<=0;
                    end
                    state<=ranges_ok ? WAIT_FETCH : COMPLETE;
                end
                WAIT_FETCH: if (aborting) state<=GIVE_FETCH;
                            else if (memory_granted) state<=FETCH_ADDRESS;
                FETCH_ADDRESS: if (memory_response.arready) state<=FETCH_DATA;
                FETCH_DATA: if (memory_response.rvalid) begin
                    if (!good_read) done_status<=BAD_READ;
                    if (!memory_response.rlast) state<=FETCH_DRAIN;
                    else if (aborting || !good_read || fetch_remaining<=32) state<=GIVE_FETCH;
                    else begin
                        fetch_remaining<=fetch_remaining-17'd32;
                        fetch_address<=fetch_address+33'd32;
                        fetch_index<=fetch_index+1'b1;
                        state<=FETCH_ADDRESS;
                    end
                end
                FETCH_DRAIN: if (memory_response.rvalid && memory_response.rlast) state<=GIVE_FETCH;
                GIVE_FETCH: if (!memory_granted) begin
                    if (aborting) state<=CODEC_ABORT;
                    else state<=done_status==0 ? LOAD_INPUT : COMPLETE;
                end
                LOAD_INPUT: state<=aborting ? CODEC_ABORT : STAGE_BYTE;
                STAGE_BYTE: if (aborting) state<=CODEC_ABORT;
                            else begin
                    // Separate the BRAM word and byte mux from the
                    // decoder-facing ready/valid stream.
                    held_codec_byte <= input_word[7:0];
                    held_codec_last <= input_left == 1;
                    state <= SEND_INPUT;
                end
                SEND_INPUT: if (aborting) state<=CODEC_ABORT;
                            else if (codec_s_ready) begin
                    input_left<=input_left-1'b1;
                    send_lane<=next_send_lane;
                    if (codec_s_last) state<=CODEC_END;
                    else if (send_lane==31) begin
                        send_index<=send_index+1'b1;
                        state<=LOAD_INPUT;
                    end else begin
                        held_codec_byte <= input_word[8*next_send_lane+:8];
                        held_codec_last <= input_left == 2;
                    end
                end
                CODEC_END: if (aborting) state <= CODEC_ABORT;
                           else if (codec_done_valid) begin
                               done_status <= codec_status;
                               state <= COMPLETE;
                           end
                CODEC_ABORT: if (codec_quiet) state<=aborting ? IDLE : COMPLETE;
                WAIT_WRITE: if (aborting) state<=GIVE_WRITE;
                            else if (memory_granted && codec_quiet) state<=LOAD_OUTPUT;
                LOAD_OUTPUT: if (aborting) state<=GIVE_WRITE;
                             else begin aw_sent<=0; w_sent<=0; state<=WRITE_BEAT; end
                WRITE_BEAT: begin
                    if (memory_response.awready) aw_sent<=1;
                    if (memory_response.wready) w_sent<=1;
                    if (write_pair_done) state<=WAIT_B;
                end
                WAIT_B: if (memory_response.bvalid) begin
                    if (memory_response.bresp!=0 || memory_response.bid!=0) begin
                        done_status<=BAD_WRITE;
                        state<=GIVE_WRITE;
                    end else if (aborting || write_remaining<=32) state<=GIVE_WRITE;
                    else begin
                        write_remaining<=write_remaining-17'd32;
                        write_address<=write_address+33'd32;
                        write_index<=write_index+1'b1;
                        state<=LOAD_OUTPUT;
                    end
                end
                GIVE_WRITE: if (!memory_granted) begin
                    if (aborting || done_status==BAD_WRITE) state<=CODEC_ABORT;
                    else begin
                        if (done_status==0) output_bytes<=captured;
                        state<=COMPLETE;
                    end
                end
                COMPLETE: if (aborting) state<=CODEC_ABORT;
                          else if (done_ready) state<=IDLE;
                default: state<=IDLE;
            endcase
        end
    end
endmodule
