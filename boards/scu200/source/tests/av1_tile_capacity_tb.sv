`timescale 1ns/1ps

module av1_tile_capacity_tb;
    localparam int AW = 17, CAPACITY = 1 << AW;
    logic clk = 0, reset = 1;
    always #2.5 clk = !clk;
    logic [2:0] start = 0, submit = 0, finish = 0, ready, done, error;
    logic [2:0][3:0] symbol;
    logic [2:0][AW:0] size;
    logic [2:0][7:0] memory_data;
    logic [AW-1:0] inspect_address = 0, packet_address;
    logic packet_reads = 0;
    for (genvar t=0; t<3; t++) begin : tiles
        wire [15:0] fl = 16'd32768 - 16'(symbol[t])*16'd2048;
        wire [15:0] fh = fl - 16'd2048;
        tile_bytes #(.AW(AW), .PACKED_ULTRARAM(1)) writer (
            .clk, .reset, .start(start[t]), .submit(submit[t]), .finish(finish[t]),
            .fl, .fh, .symbol(symbol[t]), .max_symbol(4'd15), .ready(ready[t]), .done(done[t]), .error(error[t]),
            .read_address(t < 2 && packet_reads ? packet_address : inspect_address),
            .read_data(memory_data[t]), .size(size[t])
        );
    end

    logic [119:0] prefix;
    logic [4:0] prefix_length;
    logic [143:0] registered_header;
    logic [7:0] header_length;
    logic [2:0] advertised_size_width, requested_size_width = 3;
    logic header_valid, header_ready, valid_header;
    logic [7:0] header_index = 0;
    av1_hd_headers #(.WIDTH(1920), .HEIGHT(1088), .TILE_SPLIT(1024), .RENDER_HEIGHT(1080)) headers (
        .keyframe(1'b1), .base_qindex(8'd96), .valid(valid_header),
        .prefix, .prefix_length, .frame_header(registered_header), .frame_header_length(header_length),
        .tile_size_bytes(advertised_size_width)
    );

    logic submit_valid = 0, submit_ready, reject, byte_valid, byte_last, byte_ready;
    logic [7:0] byte_data;
    logic [1:0][AW:0] requested_sizes;
    av1_frame_packet #(.TILE_ADDRESS_WIDTH(AW)) packet (
        .clk, .reset, .submit_valid, .submit_ready, .header_bytes(header_length),
        .tile_size_bytes(requested_size_width), .tile_bytes(requested_sizes),
        .header_valid, .header_ready, .header_data(registered_header[8*header_index+:8]),
        .tile_address(packet_address), .tile_data(memory_data[1:0]),
        .byte_valid, .byte_last, .byte_data, .byte_ready, .reject
    );

    int ticks = 0, observed = 0, golden, frame_file, expected_length;
    logic saw_last = 0;
    assign byte_ready = ticks%11 < 7;
    assign header_valid = header_index < header_length;
    always @(posedge clk) if (!reset) begin
        ticks <= ticks+1;
        if (header_valid && header_ready) header_index <= header_index+1'b1;
        if (byte_valid && byte_ready) begin
            int expected_byte;
            expected_byte = $fgetc(golden);
            if (expected_byte < 0 || byte_data !== 8'(expected_byte) ||
                byte_last !== (observed+1 == expected_length))
                $fatal(1,"Frame packet mismatch at offset %0d expected=%0h got=%0h",observed,expected_byte,byte_data);
            $fwrite(frame_file,"%c",byte_data);
            observed <= observed+1;
            if (byte_last) saw_last <= 1;
        end
    end

    task automatic encode(input int lane, input string path, input int expected_size, input bit expect_overflow);
        int input_file, value;
        input_file = $fopen(path,"rb");
        if (!input_file) $fatal(1,"Missing symbols %s",path);
        value = $fgetc(input_file);
        while (value >= 0 && !error[lane]) begin
            symbol[lane] = 4'(value);
            submit[lane] = 1;
            do @(posedge clk); while (!ready[lane] && !error[lane]);
            @(negedge clk);
            submit[lane] = 0;
            value = $fgetc(input_file);
        end
        $fclose(input_file);
        if (expect_overflow) begin
            if (error[lane] !== 1'b1 || done[lane] !== 1'b0 || size[lane] != CAPACITY || ready[lane] !== 1'b0)
                $fatal(1,"Writer overflow did not stop at exactly %0d bytes (size=%0d)",CAPACITY,size[lane]);
        end else begin
            while (!ready[lane] && !error[lane]) @(negedge clk);
            finish[lane] = 1;
            @(negedge clk);
            finish[lane] = 0;
            while (!done[lane] && !error[lane]) @(negedge clk);
            if (error[lane] || !done[lane] || size[lane] != expected_size)
                $fatal(1,"Wrong tile %0d size/status. Expected %0d bytes, got %0d",lane,expected_size,size[lane]);
        end
    endtask

    task automatic inspect(input int lane, address, input string path);
        int oracle, value;
        oracle = $fopen(path,"rb");
        if (!oracle || $fseek(oracle,address,0) != 0) $fatal(1,"Missing tile bytes in %s",path);
        value = $fgetc(oracle);
        inspect_address = AW'(address);
        @(negedge clk);
        if (value < 0 || memory_data[lane] !== 8'(value))
            $fatal(1,"Tile %0d address %0d expected=%0h got=%0h",lane,address,value,memory_data[lane]);
        $fclose(oracle);
    endtask

    task automatic offer(input int left_size, right_size, width, input bit expect_reject);
        if (!submit_ready) $fatal(1,"Frame packet did not retire prior work");
        requested_sizes[0] = (AW+1)'(left_size);
        requested_sizes[1] = (AW+1)'(right_size);
        requested_size_width = 3'(width);
        submit_valid = 1;
        @(negedge clk);
        submit_valid = 0;
        if (reject !== expect_reject || (expect_reject && (!submit_ready || byte_valid)))
            $fatal(1,"Unexpected frame packet acceptance status for %0d/%0d and width %0d",left_size,right_size,width);
    endtask

    initial begin
        int cfg, left_size, right_size, restart_size;
        cfg = $fopen("sizes.txt","r");
        golden = $fopen("golden.obu","rb");
        frame_file = $fopen("encoded.obu","wb");
        if (!cfg || !golden || !frame_file ||
            $fscanf(cfg,"%d %d %d %d",left_size,right_size,restart_size,expected_length) != 4)
            $fatal(1,"Missing tile capacity fixtures");
        $fclose(cfg);
        repeat (3) @(negedge clk);
        reset = 0;
        if (!valid_header || header_length != 12 || advertised_size_width != 3)
            $fatal(1,"Incorrect HD tile-size header configuration");
        fork
            encode(0,"tile-0.symbols",left_size,0);
            encode(1,"tile-1.symbols",right_size,0);
            encode(2,"tile-2.symbols",CAPACITY,1);
        join
        for (int offset=0; offset<8; offset++) begin
            inspect(0,offset,"tile-0.tile");
            inspect(0,65532+offset,"tile-0.tile");
            inspect(1,offset,"tile-1.tile");
            inspect(1,65532+offset,"tile-1.tile");
            inspect(2,offset,"tile-2.tile");
        end
        $display("AV1_TILE_CAPACITY_WRITERS left=%0d right=%0d overflow=%0d addresses=17",
                 int'(size[0]),int'(size[1]),int'(size[2]));
        start[2] = 1;
        @(negedge clk);
        start[2] = 0;
        if (error[2] || size[2] != 0) $fatal(1,"Overflowed writer did not clear on restart");
        encode(2,"restart.symbols",restart_size,0);
        for (int offset=0; offset<restart_size; offset++) inspect(2,offset,"restart.tile");

        offer(CAPACITY+1,1,3,1);
        offer(1,CAPACITY+1,3,1);
        offer(CAPACITY,65536,3,1);
        offer(65537,1,2,1);
        for (int i=0; i<prefix_length; i++) begin
            if ($fgetc(golden) != int'(prefix[8*i+:8])) $fatal(1,"Incorrect sequence prefix byte %0d",i);
            $fwrite(frame_file,"%c",prefix[8*i+:8]);
            observed++;
        end
        packet_reads = 1;
        offer(left_size,right_size,3,0);
        while (!saw_last) @(negedge clk);
        if (!submit_ready || observed != expected_length || $fgetc(golden) >= 0)
            $fatal(1,"Packet framing did not end at the final tile byte");
        $fclose(golden);
        $fclose(frame_file);
        $display("AV1_TILE_CAPACITY_PASS tile0=%0d tile1=%0d frame_bytes=%0d rejects=4 restart=%0d",
                 left_size,right_size,observed,restart_size);
        $finish;
    end

    initial begin
        #30000000;
        $fatal(1,"Tile capacity watchdog size0=%0d size1=%0d size2=%0d observed=%0d",size[0],size[1],size[2],observed);
    end
endmodule
