`timescale 1ns/1ps

module av1_fixed_picture_tb #(
    parameter bit PRORES_INGRESS = 0,
    parameter int HEIGHT = 64,
    parameter bit PARALLEL_TILES = 0,
    parameter int FULL_TILE_ADDRESS_WIDTH = 16,
    parameter bit NO_FLUSH_FAST_PATH = 0,
    parameter bit RETIRE_NO_FLUSH_AT_COMMIT = 0,
    parameter bit REUSE_BASE_SIGN_RECORD = 0
);
    localparam bit FULL_PICTURE = HEIGHT == 1088;
    localparam int WIDTH = FULL_PICTURE ? 1920 : 128, LUMA = WIDTH*HEIGHT, FRAME = LUMA*3/2;
    localparam int Y_PITCH = FULL_PICTURE ? 2048 : WIDTH;
    localparam int C_PITCH = Y_PITCH/2;
    localparam int SLOT_STRIDE = FULL_PICTURE ? 4*1024*1024 : (HEIGHT == 64 ? 16384 : 32768);
    localparam int VISIBLE_HEIGHT = FULL_PICTURE ? 1080 : HEIGHT;
    localparam int U_OFFSET = Y_PITCH*HEIGHT, V_OFFSET = U_OFFSET + C_PITCH*HEIGHT/2;
    localparam logic [63:0] BASE = 64'h84000000;
    logic clk = 0, ddr_clk = 0, reset = 1;
    always #2.5 clk = !clk;
    initial begin
        #0.25;
        forever #3.5 ddr_clk = !ddr_clk;
    end
    logic pixel_valid, pixel_ready, source_valid, source_good, source_ready, capture_open;
    logic [1:0] pixel_plane;
    logic [10:0] pixel_x, pixel_y;
    logic [31:0] pixel_data;
    logic [14:0] round_dc, round_ac, quant_dc, quant_ac, dequant_dc, dequant_ac;
    logic read_valid, read_ready, response_valid, response_error, response_ready;
    logic write_valid, write_flush, read_invalidate, write_ready, write_idle, memory_error;
    logic [63:0] read_address, write_address;
    logic [31:0] response_word, write_word;
    logic byte_valid, byte_last, byte_keyframe, byte_ready;
    logic [7:0] byte_data;
    logic result_valid, result_good, result_ready = 0;
    logic soft_reset = 0, soft_reset_done, error;
    logic [4:0] encoder_state;
    logic [10:0] encoder_x, encoder_y;
    logic [1:0] encoder_plane;
    logic both_tiles_active, transform_and_tile_active;

    logic arvalid, arready, rvalid, rready, rlast;
    logic awvalid, awready, wvalid, wready, wlast, bvalid, bready;
    logic [63:0] araddr, awaddr;
    logic [255:0] rdata, wdata;
    logic [31:0] wstrb;
    logic [7:0] arlen, awlen;
    wire [1:0] shared_arready, shared_rvalid, shared_rlast, shared_awready, shared_wready, shared_bvalid;
    wire [1:0][255:0] shared_rdata;
    assign {arready,rvalid,rlast,awready,wready,bvalid} =
        {shared_arready[1],shared_rvalid[1],shared_rlast[1],
         shared_awready[1],shared_wready[1],shared_bvalid[1]};
    assign rdata = shared_rdata[1];
    queued_shared_ddr_model #(.FRAME_BASE(BASE), .PACKET_BYTES(4096)) ddr (
        .reset, .memory_clk(ddr_clk), .client_clk({clk,clk}),
        .arvalid({arvalid,1'b0}), .arready(shared_arready), .araddr({araddr,64'b0}), .arlen({arlen,8'b0}),
        .rvalid(shared_rvalid), .rready({rready,1'b0}), .rdata(shared_rdata), .rlast(shared_rlast),
        .awvalid({awvalid,1'b0}), .awready(shared_awready), .awaddr({awaddr,64'b0}), .awlen({awlen,8'b0}),
        .wvalid({wvalid,1'b0}), .wready(shared_wready), .wdata({wdata,256'b0}), .wstrb({wstrb,32'b0}),
        .wlast({wlast,1'b0}), .bvalid(shared_bvalid), .bready({bready,1'b0}),
        .reserved_slots(), .contested_slots(), .mixed_client_slots(), .packet_read_beats(),
        .packet_write_beats(), .frame_read_beats(), .frame_write_beats()
    );

    logic packet_valid = 0, packet_ready, packet_last = 0;
    logic [287:0] packet_data;
    logic raw_pixel_valid = 0, raw_source_valid = 0, raw_source_good = 0;
    logic [1:0] raw_pixel_plane;
    logic [10:0] raw_pixel_x, raw_pixel_y;
    logic [31:0] raw_pixel_data;
    if (PRORES_INGRESS) begin : live
        if (HEIGHT != 64 && !FULL_PICTURE) initial $fatal(1,"Unsupported ProRes test geometry");
        prores_av1_fixed_axi #(.FULL_PICTURE(FULL_PICTURE), .PARALLEL_TILES(PARALLEL_TILES),
            .FULL_TILE_ADDRESS_WIDTH(FULL_TILE_ADDRESS_WIDTH), .NO_FLUSH_FAST_PATH(NO_FLUSH_FAST_PATH),
            .RETIRE_NO_FLUSH_AT_COMMIT(RETIRE_NO_FLUSH_AT_COMMIT),
            .REUSE_BASE_SIGN_RECORD(REUSE_BASE_SIGN_RECORD)) endpoint (
            .clk, .reset, .soft_reset, .soft_reset_done, .in_valid(packet_valid), .in_last(packet_last),
            .in_data(packet_data), .in_ready(packet_ready), .byte_valid, .byte_ready, .byte_data,
            .byte_last, .keyframe(byte_keyframe), .error,
            .arvalid, .arready, .araddr, .arlen, .arsize(), .arburst(), .rvalid, .rready,
            .rdata, .rresp(2'b0), .rlast, .awvalid, .awready, .awaddr, .awlen, .awsize(), .awburst(),
            .wvalid, .wready, .wdata, .wstrb, .wlast, .bvalid, .bready, .bresp(2'b0)
        );
        assign pixel_valid = endpoint.pixel_valid;
        assign pixel_ready = endpoint.pixel_ready;
        assign capture_open = endpoint.capture_open;
        assign write_valid = endpoint.write_valid;
        assign write_ready = endpoint.write_ready;
        assign write_address = endpoint.write_address;
        assign write_word = endpoint.write_word;
        assign result_valid = endpoint.result_valid;
        assign result_good = endpoint.result_good;
        assign encoder_state = endpoint.codec.state;
        assign encoder_x = endpoint.codec.block_x;
        assign encoder_y = endpoint.codec.block_y;
        assign encoder_plane = endpoint.codec.plane;
        wire left_active = endpoint.codec.tiles[0].syntax.state != 0;
        wire right_active = endpoint.codec.tiles[1].syntax.state != 0;
        assign both_tiles_active = left_active && right_active;
        assign transform_and_tile_active = encoder_state == 8 && (left_active || right_active);
    end else begin : raw
        av1_fixed_picture_encoder #(
            .WIDTH(WIDTH), .HEIGHT(HEIGHT), .RENDER_HEIGHT(VISIBLE_HEIGHT),
            .TILE_SPLIT(FULL_PICTURE ? 1024 : 64), .Y_PITCH(Y_PITCH), .C_PITCH(C_PITCH),
            .SLOT_STRIDE(SLOT_STRIDE), .TILE_ADDRESS_WIDTH(FULL_PICTURE ? FULL_TILE_ADDRESS_WIDTH : 13),
            .CDF_FILE("fixed-cdfs.hex"), .PACKED_ULTRARAM(1), .PARALLEL_TILES(PARALLEL_TILES),
            .NO_FLUSH_FAST_PATH(NO_FLUSH_FAST_PATH), .RETIRE_NO_FLUSH_AT_COMMIT(RETIRE_NO_FLUSH_AT_COMMIT),
            .REUSE_BASE_SIGN_RECORD(REUSE_BASE_SIGN_RECORD)
        ) codec (
            .clk, .reset, .pixel_valid, .pixel_ready, .pixel_plane, .pixel_x, .pixel_y, .pixel_data,
            .source_valid, .source_good, .source_ready, .capture_open, .prepared_source_base(64'd0),
            .round_dc, .round_ac, .quant_dc, .quant_ac, .dequant_dc, .dequant_ac,
            .read_valid, .read_ready, .read_address, .response_valid, .response_error, .response_ready,
            .response_word, .response_source_pixels(128'd0), .response_reference_pixels(128'd0),
            .write_valid, .write_flush, .read_invalidate, .write_ready, .write_idle,
            .memory_error, .write_address, .write_word,
            .byte_valid, .byte_last, .byte_keyframe, .byte_ready, .byte_data,
            .result_valid, .result_good, .result_ready
        );
        pitched_word_ddr #(.WRITE_GATHER_LINES(4), .READ_BURST_BEATS(4)) memory (
            .clk, .reset, .soft_reset(1'b0), .soft_reset_done(), .write_valid, .write_flush,
            .write_ready, .write_idle, .write_error(memory_error), .write_address, .write_word,
            .read_valid, .read_invalidate, .read_ready, .read_address,
            .response_valid, .response_ready, .response_word, .response_error,
            .arvalid, .arready, .araddr, .arlen, .rvalid, .rready, .rdata, .rresp(2'b0), .rlast,
            .awvalid, .awready, .awaddr, .awlen, .wvalid, .wready, .wdata, .wstrb, .wlast,
            .bvalid, .bready, .bresp(2'b0)
        );
        assign encoder_state = codec.state;
        assign encoder_x = codec.block_x;
        assign encoder_y = codec.block_y;
        assign encoder_plane = codec.plane;
        wire left_active = codec.tiles[0].syntax.state != 0;
        wire right_active = codec.tiles[1].syntax.state != 0;
        assign both_tiles_active = left_active && right_active;
        assign transform_and_tile_active = encoder_state == 8 && (left_active || right_active);
        assign pixel_valid = raw_pixel_valid;
        assign pixel_plane = raw_pixel_plane;
        assign pixel_x = raw_pixel_x;
        assign pixel_y = raw_pixel_y;
        assign pixel_data = raw_pixel_data;
        assign source_valid = raw_source_valid;
        assign source_good = raw_source_good;
    end

    int cycles = 0, frame = 0, bytes = 0, frame_bytes = 0, source_words = 0, output_words = 0;
    int frame_cycles = 0, tile_overlap = 0, transform_overlap = 0;
    int file_out, reference_file, input_file, factor_file, size_file;
    logic [7:0] expected[FRAME];
    assign byte_ready = cycles%7 != 3;
    always @(posedge clk) if (!reset) begin
        cycles <= cycles+1;
        if (both_tiles_active) tile_overlap <= tile_overlap+1;
        if (transform_and_tile_active) transform_overlap <= transform_overlap+1;
        if (pixel_valid && pixel_ready) source_words <= source_words+1;
        if (write_valid && write_ready && !capture_open) begin
            int offset, source_index, column, pix_width;
            offset = int'((write_address-BASE)%SLOT_STRIDE);
            pix_width = WIDTH;
            if (offset < U_OFFSET) begin
                column = offset % Y_PITCH;
                source_index = (offset/Y_PITCH)*WIDTH + column;
            end else begin
                bit v_plane;
                v_plane = offset >= V_OFFSET;
                offset -= v_plane ? V_OFFSET : U_OFFSET;
                pix_width = WIDTH/2;
                column = offset % C_PITCH;
                source_index = LUMA + (v_plane ? LUMA/4 : 0) + (offset/C_PITCH)*pix_width + column;
            end
            if (column > pix_width-4 || source_index < 0 || source_index > FRAME-4)
                $fatal(1,"Unexpected reconstruction address %x",write_address);
            for (int lane=0; lane<4; lane++)
                if (write_word[8*lane+:8] !== expected[source_index+lane])
                    $fatal(1,"Reconstruction mismatch frame=%0d sample=%0d expected=%x got=%x",
                            frame,source_index+lane,expected[source_index+lane],write_word[8*lane+:8]);
            output_words <= output_words + 1;
        end
        if (byte_valid && byte_ready) begin
            if (byte_keyframe != (frame == 0)) $fatal(1,"Incorrect frame type");
            $fwrite(file_out,"%c",byte_data);
            bytes <= bytes+1;
            if (byte_last) begin
                $display("AV1_FIXED_PICTURE_FRAME frame=%0d key=%b bytes=%0d cycle=%0d",
                         frame,byte_keyframe,frame_bytes+1,cycles);
                $display("AV1_FIXED_TILE_SCHEDULE frame=%0d parallel=%0d cycles=%0d tile_overlap=%0d transform_overlap=%0d",
                         frame,PARALLEL_TILES,cycles-frame_cycles,tile_overlap,transform_overlap);
                if (PARALLEL_TILES != (tile_overlap != 0))
                    $fatal(1,"Incorrect tile concurrency with PARALLEL_TILES=%0d",PARALLEL_TILES);
                frame_cycles <= cycles;
                tile_overlap <= 0;
                transform_overlap <= 0;
                frame_bytes <= 0;
            end else frame_bytes <= frame_bytes + 1;
        end
    end

    task automatic send_i420;
        for (int p=0; p<3; p++)
            for (int row=0; row<(p == 0 ? HEIGHT : HEIGHT/2); row++)
                for (int col=0; col<(p == 0 ? WIDTH : WIDTH/2); col+=4) begin
                    raw_pixel_valid = 1;
                    raw_pixel_plane = 2'(p);
                    raw_pixel_x = 11'(col);
                    raw_pixel_y = 11'(row);
                    for (int lane=0; lane<4; lane++) begin
                        int value;
                        value=$fgetc(input_file);
                        if (value < 0) $fatal(1,"Short cropped input");
                        raw_pixel_data[8*lane+:8] = 8'(value);
                    end
                    do @(posedge clk); while (!pixel_ready);
                    @(negedge clk);
                end
        raw_pixel_valid = 0;
        raw_source_valid = 1;
        raw_source_good = 1;
        do @(posedge clk); while (!source_ready);
        @(negedge clk);
        raw_source_valid = 0;
    endtask

    task automatic send_prores(input string path, input int byte_count);
        int packet_file;
        packet_file = $fopen(path,"rb");
        if (!packet_file || byte_count <= 0) $fatal(1,"Missing ProRes picture %s",path);
        for (int i=0; i<byte_count; i+=32) begin
            packet_data = 0;
            for (int lane=0; lane<32 && i+lane<byte_count; lane++) begin
                int value;
                value=$fgetc(packet_file);
                if (value < 0) $fatal(1,"Short ProRes picture %s",path);
                packet_data[8*lane+:8] = 8'(value);
                packet_data[256+lane] = 1;
            end
            packet_valid = 1;
            packet_last = i+32 >= byte_count;
            do @(posedge clk); while (!packet_ready);
            @(negedge clk);
        end
        packet_valid = 0;
        packet_last = 0;
        $fclose(packet_file);
    endtask

    initial begin
        factor_file = $fopen("quant.txt","r");
        reference_file = $fopen("tile-recon.i420","rb");
        input_file = $fopen("crop.i420","rb");
        size_file = PRORES_INGRESS ? $fopen("sizes.txt","r") : 0;
        if (!input_file || !reference_file || !factor_file || (PRORES_INGRESS && !size_file) ||
            $fscanf(factor_file,"%d %d %d %d %d %d",round_dc,round_ac,quant_dc,quant_ac,dequant_dc,dequant_ac) != 6)
            $fatal(1,"Missing fixed-mode picture vectors");
        repeat (6) @(negedge clk);
        reset = 0;
        @(negedge clk);
        for (frame=0; frame<3; frame++) begin
            int prior_input, prior_output, length, value;
            prior_input = source_words;
            prior_output = output_words;
            for (int i=0; i<FRAME; i++) begin
                value = $fgetc(reference_file);
                if (value < 0) $fatal(1,"Short reconstruction oracle");
                expected[i] = 8'(value);
            end
            file_out = $fopen($sformatf("rtl-%0d.obu",frame),"wb");
            if (PRORES_INGRESS) begin
                if ($fscanf(size_file,"%d",length) != 1) $fatal(1,"Missing ProRes size");
                send_prores($sformatf("packet-%0d.icpf",frame),length);
            end else send_i420();
            while (!result_valid) @(negedge clk);
            if (!result_good || source_words-prior_input != FRAME/4 || output_words-prior_output != FRAME/4)
                $fatal(1,"Incomplete picture %0d in=%0d reconstruct=%0d",frame,
                    source_words-prior_input,output_words-prior_output);
            $fclose(file_out);
            result_ready = 1;
            @(negedge clk);
            result_ready = 0;
        end
        if (PRORES_INGRESS) begin
            int golden_bytes, rejected_length;
            golden_bytes = bytes;
            if ($fscanf(size_file,"%d",rejected_length) != 1) $fatal(1,"Missing malformed ProRes size");
            send_prores("reject.icpf",rejected_length);
            while (!error) @(negedge clk);
            if (bytes != golden_bytes) $fatal(1,"Invalid ProRes produced AV1 bytes");
            soft_reset = 1;
            while (!soft_reset_done) @(negedge clk);
            soft_reset = 0;
            @(negedge clk);
            if (!capture_open || error) $fatal(1,"Soft reset did not rearm the AV1 endpoint");
            $display("AV1_FIXED_PICTURE_REJECTION_PASS");
        end
        $display("AV1_FIXED_PICTURE_PASS frames=3 bytes=%0d prores=%0d",bytes,PRORES_INGRESS);
        $finish;
    end

    initial begin
        #(FULL_PICTURE ? 650000000 : 120000000);
        $fatal(1,"Fixed-mode picture watchdog state=%0d frame=%0d block=%0d,%0d plane=%0d",
               encoder_state,frame,encoder_x,encoder_y,encoder_plane);
    end
endmodule
