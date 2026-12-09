`timescale 1ns/1ps

module av1_picture_store_tb #(
    parameter bit FULL_SIZE = 0,
    parameter bit PARALLEL_TILES = 0
);
    localparam int WIDTH = FULL_SIZE ? 1920 : 80, HEIGHT = FULL_SIZE ? 1080 : 72;
    localparam int SPLIT = FULL_SIZE ? 1024 : 64, PITCH = FULL_SIZE ? 2048 : 128, CPITCH = PITCH/2;
    localparam logic [63:0] BASE = 64'h84000000;
    localparam int STRIDE = FULL_SIZE ? 4*1024*1024 : 16384;
    logic clk = 0, ddr_clk = 0, reset = 1;
    always #2.5 clk = !clk;
    initial begin
        #0.25;
        forever #3.5 ddr_clk = !ddr_clk;
    end

    logic capture_open, pixel_valid = 0, pixel_ready;
    logic [1:0] pixel_plane, recon_plane;
    logic [10:0] pixel_x, pixel_y, recon_x, recon_y;
    logic [31:0] pixel_data, recon_data;
    logic source_valid = 0, source_good, source_ready;
    logic block_valid, block_ready = 0, block_tile, first_in_tile, last_in_tile, last_in_picture;
    logic above_available, left_available;
    logic [10:0] block_x, block_y;
    logic [4:0] block_rows;
    logic [1:0] tile_available = 2'b11;
    logic block_done = 0, block_good, block_done_ready, reference_valid;
    logic [63:0] source_base, reference_base, reconstruction_base;
    logic recon_valid = 0, recon_ready;
    logic encoded_valid = 0, encoded_good, encoded_ready, result_valid, result_good, result_ready = 0;
    logic write_valid, write_flush, read_invalidate, write_ready, write_idle, memory_error;
    logic [63:0] write_address;
    logic [31:0] write_word;
    av1_picture_store #(.WIDTH(WIDTH), .HEIGHT(HEIGHT), .TILE_SPLIT(SPLIT), .Y_PITCH(PITCH),
        .C_PITCH(CPITCH), .BASE(BASE), .SLOT_STRIDE(STRIDE), .PARALLEL_TILES(PARALLEL_TILES)) dut (
        .abort_picture(1'b0), .prepared_source_base(64'd0), .*
    );

    logic read_valid = 0, read_ready, response_valid, response_ready = 0, response_error;
    logic [63:0] read_address;
    logic [31:0] response_word;
    logic arvalid, arready, rvalid, rready, rlast;
    logic awvalid, awready, wvalid, wready, wlast, bvalid, bready;
    logic [63:0] araddr, awaddr;
    logic [255:0] rdata, wdata;
    logic [31:0] wstrb;
    logic [7:0] arlen, awlen;
    logic [1:0] bresp = 0;
    int reads, writes;
    if (FULL_SIZE) begin : geometry_only
        assign write_ready = 1;
        assign write_idle = 1;
        assign memory_error = 0;
        assign reads = 0;
        assign writes = 0;
    end else begin : lpddr_model
    pitched_word_ddr #(.WRITE_GATHER_LINES(4), .READ_BURST_BEATS(4)) memory (
        .clk, .reset, .soft_reset(1'b0), .soft_reset_done(), .write_valid, .write_flush,
        .write_ready, .write_idle, .write_error(memory_error), .write_address, .write_word,
        .read_valid, .read_invalidate, .read_ready, .read_address, .response_valid, .response_ready,
        .response_word, .response_error, .arvalid, .arready, .araddr, .arlen, .rvalid, .rready,
        .rdata, .rresp(2'b0), .rlast, .awvalid, .awready, .awaddr, .awlen, .wvalid, .wready,
        .wdata, .wstrb, .wlast, .bvalid, .bready, .bresp
    );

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
        .packet_write_beats(), .frame_read_beats(reads), .frame_write_beats(writes)
    );
    end

    function automatic logic [31:0] word_pattern(input int tag, p, x, y, reconstructed);
        return {8'(tag), 8'(x+reconstructed), 8'(y), 8'(p)};
    endfunction

    function automatic logic [63:0] address(input logic [63:0] base, input int p, x, y);
        case (p)
            0: return base + y*PITCH + x;
            1: return base + HEIGHT*PITCH + y*CPITCH + x;
            default: return base + HEIGHT*PITCH + (HEIGHT/2+y)*CPITCH + x;
        endcase
    endfunction

    task automatic read_word(input logic [63:0] pointer, input logic [31:0] expected);
        read_address = pointer;
        read_valid = 1;
        do @(posedge clk); while (!read_ready);
        @(negedge clk);
        read_valid = 0;
        response_ready = 1;
        do @(posedge clk); while (!response_valid);
        if (response_error || response_word !== expected)
            $fatal(1,"DDR read %h expected %h got %h",pointer,expected,response_word);
        @(negedge clk);
        response_ready = 0;
    endtask

    task automatic capture(input int tag, input bit good);
        for (int p=0; p<3; p++)
            for (int y=0; y<(p == 0 ? HEIGHT : HEIGHT/2); y++)
                for (int x=0; x<(p == 0 ? WIDTH : WIDTH/2); x+=4) begin
                    pixel_valid = 1;
                    pixel_plane = 2'(p);
                    pixel_x = 11'(x);
                    pixel_y = 11'(y);
                    pixel_data = word_pattern(tag,p,x,y,0);
                    do @(posedge clk); while (!pixel_ready);
                    @(negedge clk);
                end
        pixel_valid = 0;
        source_valid = 1;
        source_good = good;
        do @(posedge clk); while (!source_ready);
        @(negedge clk);
        source_valid = 0;
    endtask

    task automatic process_picture(input int tag, last_tag, input bit accept_encoded);
        bit [((WIDTH+15)/16)*((HEIGHT+15)/16)-1:0] seen;
        int index, x, y, rows, expected_tile, key_first, expected_order;
        int last_order[2], last_tile, completed, tile_switches;
        logic [63:0] last_base, destination;
        last_base = reference_base;
        destination = reconstruction_base;
        seen = 0;
        key_first = last_tag == 0;
        last_order[0] = -1;
        last_order[1] = -1;
        last_tile = -1;
        completed = 0;
        tile_switches = 0;
        while (!(&seen)) begin
            while (!block_valid) @(negedge clk);
            x = int'(block_x);
            y = int'(block_y);
            rows = y+16 <= HEIGHT ? 16 : HEIGHT-y;
            expected_tile = x >= SPLIT;
            index = (y/16)*(WIDTH/16) + x/16;
            // Form order independently from integer superblock and quadrant coordinates.
            expected_order = 512*(y/64) + 16*(x/64) +
                             4*((y/32)%2)*2 + 4*((x/32)%2) + 2*((y/16)%2) + (x/16)%2;
            if (seen[index] || expected_order <= last_order[expected_tile] || block_rows != rows ||
                (!PARALLEL_TILES && expected_tile < last_tile) ||
                block_tile != expected_tile || reference_valid != !key_first ||
                first_in_tile != (x == (expected_tile ? SPLIT : 0) && y == 0) ||
                last_in_tile != (x == (expected_tile ? WIDTH-16 : SPLIT-16) && y == HEIGHT-8) ||
                last_in_picture != (completed == $bits(seen)-1) ||
                above_available != (y != 0) || left_available != (x != (expected_tile ? SPLIT : 0)))
                $fatal(1,"Bad block schedule tag=%0d x=%0d y=%0d",tag,x,y);
            if (PARALLEL_TILES && completed == 0) begin
                // The first offer is held under backpressure before credits change.
                @(negedge clk);
                tile_available = 2'b10;
                @(negedge clk);
            end
            repeat ((index%3)+1) begin
                @(negedge clk);
                if (!block_valid || block_x != x || block_y != y || reference_base != last_base)
                    $fatal(1,"Block or reference moved under backpressure");
            end
            tile_available = 2'b11;
            seen[index] = 1;
            completed++;
            last_order[expected_tile] = expected_order;
            if (last_tile >= 0 && last_tile != expected_tile) tile_switches++;
            last_tile = expected_tile;
            block_ready = 1;
            @(negedge clk);
            block_ready = 0;
            for (int p=0; p<3; p++)
                for (int row=0; row<(p == 0 ? rows : rows/2); row++)
                    for (int col=0; col<(p == 0 ? 16 : 8); col+=4) begin
                        int px, py;
                        px = (p == 0 ? x : x/2) + col;
                        py = (p == 0 ? y : y/2) + row;
                        if (!FULL_SIZE) begin
                            read_word(address(source_base,p,px,py),word_pattern(tag,p,px,py,0));
                            if (!key_first)
                                read_word(address(last_base,p,px,py),word_pattern(last_tag,p,px,py,71));
                        end
                        recon_valid = 1;
                        recon_plane = 2'(p);
                        recon_x = 11'(px);
                        recon_y = 11'(py);
                        recon_data = word_pattern(tag,p,px,py,71);
                        do @(posedge clk); while (!recon_ready);
                        @(negedge clk);
                        recon_valid = 0;
                    end
            block_good = 1;
            block_done = 1;
            do @(posedge clk); while (!block_done_ready);
            @(negedge clk);
            block_done = 0;
        end
        if (PARALLEL_TILES && tile_switches < 2)
            $fatal(1,"The scheduler did not return to a previously active tile");
        while (!encoded_ready) @(negedge clk);
        if (!write_idle || reference_base != last_base || reference_valid != !key_first)
            $fatal(1,"Reference changed before full picture completion");
        repeat (6) @(negedge clk);
        encoded_valid = 1;
        encoded_good = accept_encoded;
        @(negedge clk);
        encoded_valid = 0;
        if (!result_valid || result_good != accept_encoded ||
            reference_base != (accept_encoded ? destination : last_base) ||
            reference_valid != (accept_encoded || !key_first))
            $fatal(1,"Wrong reference at encode commit");
        $display("AV1_PICTURE_STORE_FRAME tag=%0d previous=%0d committed=%0d blocks=%0d",
                 tag,last_tag,accept_encoded,$countones(seen));
    endtask

    task automatic acknowledge(input bit good);
        while (!result_valid) @(negedge clk);
        if (result_good != good || capture_open) $fatal(1,"Wrong picture result");
        result_ready = 1;
        @(negedge clk);
        result_ready = 0;
        if (!capture_open) $fatal(1,"Next source did not open");
    endtask

    initial begin
        repeat (6) @(negedge clk);
        reset = 0;
        @(negedge clk);
        capture(1,1);
        process_picture(1,0,1);
        acknowledge(1);
        if (FULL_SIZE) begin
            $display("AV1_HD_GEOMETRY_PASS blocks=8160");
            if (PARALLEL_TILES) $display("AV1_PARALLEL_GEOMETRY_PASS blocks=8160");
            $finish;
        end
        capture(2,0);
        while (!result_valid) begin
            @(negedge clk);
            if (block_valid || encoded_ready) $fatal(1,"Invalid source reached coding");
        end
        acknowledge(0);
        capture(3,1);
        process_picture(3,1,1);
        acknowledge(1);
        capture(4,1);
        process_picture(4,3,0);
        acknowledge(0);
        capture(5,1);
        process_picture(5,3,1);
        acknowledge(1);
        $display("AV1_PICTURE_STORE_PASS commits=3 rejected=2 ddr_reads=%0d ddr_writes=%0d",reads,writes);
        $finish;
    end

    initial begin
        #20000000;
        $fatal(1,"AV1 picture store watchdog");
    end
endmodule
