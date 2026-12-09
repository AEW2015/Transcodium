`timescale 1ns/1ps
module codec_stream_tail_tb;
    logic clk = 0;
    always #2 clk = !clk;
    logic reset = 1, codec_valid = 0, codec_ready, source_open_valid, source_ready;
    logic source_valid = 0, source_last = 0, hevc_valid, hevc_last, hevc_ready = 0, protocol_error;
    logic [31:0] codec_bytes, source_open_bytes;
    logic [287:0] source_data = 0;

    codec_stream_slots #(.MAX_INPUT_PACKET_BYTES(4194304), .SOURCE_WIDTH(288)) dut (
        .clk, .reset, .quiesce(1'b0), .storage_idle(1'b1), .association_idle(), .protocol_error,
        .codec_valid, .codec_slot(1'b0), .codec_ready, .codec_tag(32'b0), .codec_bytes, .codec_pts(64'b0),
        .codec_done(), .codec_done_slot(), .codec_done_ready(1'b0), .codec_status(), .codec_result_bytes(),
        .codec_result_key(), .source_open_valid, .source_open_slot(), .source_open_ready(1'b1),
        .source_open_bytes, .source_valid, .source_slot(1'b0), .source_last, .source_ready, .source_data,
        .hevc_valid, .hevc_last, .hevc_ready, .hevc_data(), .av1_valid(1'b0), .av1_last(1'b0), .av1_key(1'b0),
        .av1_ready(), .av1_data(8'b0), .result_open_valid(), .result_open_slot(),
        .result_open_ready(1'b0), .result_open_tag(), .result_open_pts(), .result_valid(), .result_slot(),
        .result_last(), .result_ready(1'b0), .result_data(), .result_commit_valid(1'b0),
        .result_commit_slot(1'b0), .result_commit_ready(), .result_commit_status(8'b0)
    );

    task automatic begin_packet(input int size);
        reset = 1;
        repeat (2) @(negedge clk);
        reset = 0;
        codec_bytes = 32'(size);
        codec_valid = 1;
        @(posedge clk);
        if (!codec_ready) $fatal(1,"Descriptor rejected at length %0d",size);
        @(negedge clk);
        codec_valid = 0;
        if (!source_open_valid || source_open_bytes != size)
            $fatal(1,"Incorrect original byte count at length %0d",size);
        @(negedge clk);
    endtask

    task automatic send_packet(input int size);
        begin_packet(size);
        for (int offset=0; offset<size; offset+=32) begin
            source_valid = 1;
            source_last = offset+32 >= size;
            for (int lane=0; lane<32; lane++) source_data[256+lane] = offset+lane<size;
            hevc_ready = 0;
            @(posedge clk);
            if (!hevc_valid || hevc_last != source_last || source_ready)
                $fatal(1,"Packed tail did not remain valid during stall at %0d of %0d",offset,size);
            @(negedge clk);
            hevc_ready = 1;
            @(posedge clk);
            if (!hevc_valid || !source_ready || hevc_last != source_last || protocol_error)
                $fatal(1,"Incorrect packed tail at %0d of %0d",offset,size);
            @(negedge clk);
        end
        source_valid = 0;
        hevc_ready = 0;
    endtask

    initial begin
        send_packet(1);
        send_packet(31);
        send_packet(32);
        send_packet(33);
        send_packet(63);
        send_packet(64);
        send_packet(65);
        send_packet(96);
        begin_packet(1);
        source_valid = 1;
        source_last = 1;
        source_data[287:256] = 32'b11;
        hevc_ready = 1;
        @(posedge clk);
        if (hevc_valid || source_ready) $fatal(1,"Invalid tail was forwarded");
        @(negedge clk);
        if (!protocol_error) $fatal(1,"Invalid tail did not raise an error");
        $display("CODEC_STREAM_TAIL_PASS lengths=8 malformed=1");
        $finish;
    end
endmodule
