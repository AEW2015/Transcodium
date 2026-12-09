`timescale 1ns/1ps

// Assemble two headers and dummy tile payloads for independent syntax parsing.
module av1_hd_headers_tb #(
    parameter int HEIGHT = 1080
);
    logic clk = 0, reset = 1;
    always #2.5 clk = !clk;
    logic keyframe = 0, valid;
    logic [7:0] base_qindex = 0;
    wire [119:0] prefix;
    wire [4:0] prefix_length;
    wire [143:0] frame_header;
    wire [7:0] frame_header_length;
    wire [2:0] tile_size_bytes;
    av1_hd_headers #(.HEIGHT(HEIGHT), .RENDER_HEIGHT(1080)) headers (.*);

    logic submit_valid = 0, submit_ready, header_valid, header_ready;
    logic [17:0] header_index = 0;
    logic [16:0] tile_address;
    logic byte_valid, byte_last, byte_ready = 0, reject;
    logic [7:0] byte_data;
    assign header_valid = header_index < frame_header_length;
    av1_frame_packet packer (
        .clk, .reset, .submit_valid, .submit_ready, .header_bytes(frame_header_length),
        .tile_size_bytes, .tile_bytes({18'd16,18'd16}), .header_valid, .header_ready,
        .header_data(frame_header[8*header_index+:8]), .tile_address, .tile_data(16'h0),
        .byte_valid, .byte_last, .byte_data, .byte_ready, .reject
    );

    task automatic make_frame(input int id, input bit key, input logic [7:0] qindex);
        int file_out, cycles;
        bit done;
        keyframe = key;
        base_qindex = qindex;
        header_index = 0;
        file_out = $fopen($sformatf("header-%0d.obu",id),"wb");
        if (!file_out) $fatal(1,"Cannot open header output");
        @(negedge clk);
        if (!valid || !submit_ready || tile_size_bytes != 3) $fatal(1,"Header did not initialize");
        for (int i=0; i<prefix_length; i++) $fwrite(file_out,"%c",prefix[8*i+:8]);
        submit_valid = 1;
        @(negedge clk);
        submit_valid = 0;
        cycles = 0;
        done = 0;
        while (!done) begin
            byte_ready = cycles % 4 != 0;
            @(posedge clk);
            if (reject) $fatal(1,"Packer rejected header test");
            if (byte_valid && byte_ready) begin
                $fwrite(file_out,"%c",byte_data);
                done = byte_last;
            end
            if (header_valid && header_ready) header_index <= header_index + 1'b1;
            @(negedge clk);
            cycles++;
            if (cycles > 128) $fatal(1,"Header packer watchdog");
        end
        $fclose(file_out);
        byte_ready = 0;
    endtask

    initial begin
        repeat (4) @(negedge clk);
        if (valid) $fatal(1,"Unsupported lossless qindex was accepted");
        reset = 0;
        make_frame(0,1,96);
        make_frame(1,0,HEIGHT == 1088 ? 96 : 148);
        make_frame(2,0,HEIGHT == 1088 ? 96 : 160);
        $display("AV1_HD_HEADER_PACK_PASS");
        $finish;
    end
endmodule
