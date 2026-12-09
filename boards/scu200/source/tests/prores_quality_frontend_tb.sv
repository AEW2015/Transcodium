`timescale 1ns/1ps

module prores_quality_frontend_tb #(
    parameter bit RECONSTRUCT_BLOCKS = 0
);
    localparam int Y_WORDS = 1920 * 1080 / 4;
    localparam int UV_WORDS = 960 * 540 / 4;
    localparam int WORDS = Y_WORDS + 2 * UV_WORDS;
    localparam int MAX_PACKET = 4 * 1024 * 1024;
    logic clk = 0, reset = 1;
    always #2.5 clk = ~clk;
    logic in_valid = 0, in_last = 0, in_ready;
    logic [287:0] in_data = 0;
    logic pixel_valid, pixel_ready = 0;
    logic [1:0] pixel_plane;
    logic [10:0] pixel_x, pixel_y;
    logic [31:0] pixel_data;
    logic frame_valid, frame_ready = 0, frame_error;
    prores_quality_frontend dut (.*);

    byte unsigned packet [MAX_PACKET];
    logic [31:0] raster [WORDS];
    bit seen [WORDS];
    int received = 0;
    int cycles = 0;
    int file_out;
    bit run_recon = 0;
    wire [2:0] recon_done;
    if (RECONSTRUCT_BLOCKS) begin : closed_loop
        for (genvar plane = 0; plane < 3; plane++) begin : components
            prores_reference_block_check #(.PLANE(plane), .N(plane == 0 ? 16 : 8)) check_block (
                .clk, .reset, .pixel_fire(pixel_valid && pixel_ready), .pixel_plane,
                .pixel_x, .pixel_y, .pixel_data, .run_recon,
                .discard_frame(frame_valid && frame_error && frame_ready), .done(recon_done[plane])
            );
        end
    end else assign recon_done = '1;
    logic held = 0;
    logic [55:0] held_word;
    always @(negedge clk) pixel_ready = !reset && cycles % 29 >= 6;

    always @(posedge clk) begin
        if (!reset) begin
            cycles <= cycles + 1;
            if (held && (!pixel_valid || {pixel_plane,pixel_x,pixel_y,pixel_data} !== held_word))
                $fatal(1,"Pixel changed under output backpressure");
            held <= pixel_valid && !pixel_ready;
            held_word <= {pixel_plane,pixel_x,pixel_y,pixel_data};
            if (pixel_valid && pixel_ready) begin
                int width, height, base, address;
                width = pixel_plane == 0 ? 1920 : 960;
                height = pixel_plane == 0 ? 1080 : 540;
                base = pixel_plane == 0 ? 0 : Y_WORDS + (int'(pixel_plane) - 1)*UV_WORDS;
                if (pixel_plane >= 3 || pixel_x >= width || pixel_y >= height || pixel_x[1:0] != 0)
                    $fatal(1,"Invalid coordinate %0d %0d %0d",pixel_plane,pixel_x,pixel_y);
                address = base + (int'(pixel_y)*width + int'(pixel_x))/4;
                if (seen[address]) $fatal(1,"Duplicate coordinate %0d",address);
                seen[address] = 1;
                raster[address] = pixel_data;
                received = received + 1;
            end
        end
    end

    task automatic run_packet(input string path, input bit expect_error, input int index);
        int source, size, started;
        source = $fopen(path,"rb");
        if (source == 0) $fatal(1,"Cannot open %s",path);
        size = $fread(packet,source);
        $fclose(source);
        if (size < 20 || size >= MAX_PACKET) $fatal(1,"Unexpected test packet length %0d",size);
        for (int i = 0; i < WORDS; i++) seen[i] = 0;
        received = 0;
        started = cycles;
        for (int offset = 0; offset < size; offset += 32) begin
            @(negedge clk);
            in_data = 0;
            for (int lane = 0; lane < 32; lane++) if (offset + lane < size) begin
                in_data[8*lane+:8] = packet[offset+lane];
                in_data[256+lane] = 1;
            end
            in_last = offset + 32 >= size;
            in_valid = 1;
            do @(posedge clk); while (!in_ready);
        end
        @(negedge clk);
        in_valid = 0;
        in_last = 0;
        wait (frame_valid);
        repeat (9) begin
            @(negedge clk);
            if (!frame_valid || frame_error !== expect_error || pixel_valid)
                $fatal(1,"Frame status, drain or error mismatch for %s",path);
        end
        if (!expect_error) begin
            if (received != WORDS) $fatal(1,"Short raster %0d of %0d",received,WORDS);
            for (int i = 0; i < WORDS; i++)
                $fwrite(file_out,"%c%c%c%c",raster[i][7:0],raster[i][15:8],raster[i][23:16],raster[i][31:24]);
            $display("PRORES_SCALED_FRAME frame=%0d bytes=%0d cycles=%0d",index,received*4,cycles-started);
        end
        frame_ready = 1;
        @(negedge clk);
        frame_ready = 0;
        if (RECONSTRUCT_BLOCKS && !expect_error) begin
            run_recon = 1;
            @(negedge clk);
            run_recon = 0;
            wait (&recon_done);
            @(negedge clk);
        end
    endtask

    string fixture;
    initial begin
        if (!$value$plusargs("ref=%s",fixture)) $fatal(1,"Missing packet fixture");
        file_out = $fopen("scaled.i420","wb");
        if (file_out == 0) $fatal(1,"Cannot create output file");
        repeat (8) @(negedge clk);
        reset = 0;
        run_packet({fixture,"/reject.icpf"},1,0);
        for (int i = 0; i < 3; i++) begin
            run_packet($sformatf("%s/packet-%0d.icpf",fixture,i),0,i);
            if (RECONSTRUCT_BLOCKS && i == 1) run_packet({fixture,"/reject-late.icpf"},1,0);
        end
        $fclose(file_out);
        $display("PRORES_QUALITY_FRONTEND_PASS frames=3");
        $finish;
    end
    initial #180000000 $fatal(1,"ProRes quality frontend watchdog");
endmodule
