`timescale 1ns/1ps
module p8_trace_tb;
    logic clk = 0;
    always #5 clk = ~clk;
    logic reset_n = 0;
    logic idle, awvalid, awready, wvalid, wready, bvalid;
    logic [63:0] awaddr;
    logic [255:0] wdata;
    logic [31:0] wstrb;
    logic [1:0] bresp, rresp;
    logic [6:0] bid, rid;
    logic arvalid, arready, rvalid, rready, rlast;
    logic [63:0] araddr;
    logic [255:0] rdata;
    logic amm_read, amm_write, amm_ready, amm_readdatavalid;
    logic [24:0] amm_address;
    logic [255:0] amm_writedata, amm_readdata;
    logic [31:0] amm_byteenable;
    logic [6:0] amm_burstcount;
    logic [255:0] memory[0:60];
    logic [7:0] fixture[0:1944];
    logic [2:0] pending;
    logic [2:0][255:0] pipeline;
    int cycle = 0;
    int writes, native_reads, delivered;
    logic begin_au, end_au, corrupted, stored_corrupted;
    logic [7:0] model_status;
    logic [16:0] model_bytes;
    logic [43:0][31:0] decoder_csrs;
    logic command_take, terminal;
    hawkeye_frame_pkg::frame_command_t command;
    hawkeye_frame_pkg::persona_result_t result;

    hawkeye_emif_batch #(.DEPTH(8), .READ_WINDOW(16), .INTERLEAVE_READS(1), .FIRST_AU_TRACE(1)) batch (
        .clk, .reset_n, .calibrated(reset_n), .idle, .awvalid, .awready, .awaddr, .awid(7'h7f),
        .wvalid, .wready, .wdata, .wstrb, .bvalid, .bready(1'b1), .bresp, .bid,
        .arvalid, .arready, .araddr, .arlen(8'd0), .arid(7'd0), .rvalid, .rready, .rlast, .rresp, .rid, .rdata,
        .amm_read, .amm_write, .amm_address, .amm_writedata, .amm_readdata, .amm_byteenable,
        .amm_burstcount, .amm_ready, .amm_readdatavalid
    );
    assign amm_ready = cycle % 7 != 2;
    assign amm_readdatavalid = pending[2];
    assign amm_readdata = pipeline[2];
    wire take_r = rvalid && rready;
    wire [255:0] codec_rdata = corrupted && delivered == 34 ? rdata ^ (256'h01 << 88) : rdata;

    p8_decoder_au_trace decoder_trace (
        .clk, .rst(!reset_n), .begin_au, .end_au, .input_offset(24'd0), .input_bytes(model_bytes),
        .ar_take(arvalid && arready), .ar_address(33'h102000000 + 33'(araddr)), .ar_len(8'd0),
        .r_take(take_r), .r_data(codec_rdata), .r_meta({rid, rresp, rlast}), .status(model_status), .csr(decoder_csrs)
    );
    p8_first_au_tag tag_trace (.clk, .rst(!reset_n), .command_take, .terminal, .command, .result);

    always @(posedge clk) begin
        cycle <= cycle + 1;
        if (!reset_n) begin
            pending <= 0;
            writes <= 0;
            native_reads <= 0;
            delivered <= 0;
        end else begin
            pending <= {pending[1:0], amm_read && amm_ready};
            pipeline[2:1] <= pipeline[1:0];
            if ((amm_read || amm_write) && amm_ready && (amm_address > 60 || amm_burstcount != 1))
                $fatal(1, "unexpected native command");
            if (amm_read && amm_ready) begin
                native_reads <= native_reads + 1;
                pipeline[0] <= memory[amm_address];
            end
            if (amm_write && amm_ready) begin
                writes <= writes + 1;
                for (int lane = 0; lane < 32; lane++)
                    if (amm_byteenable[lane]) memory[amm_address][lane*8+:8] <= amm_writedata[lane*8+:8];
            end
            if (take_r) delivered <= delivered + 1;
        end
    end

    task automatic boot();
        @(negedge clk);
        reset_n = 0;
        begin_au = 0;
        end_au = 0;
        arvalid = 0;
        rready = 0;
        awvalid = 0;
        wvalid = 0;
        terminal = 0;
        command_take = 0;
        for (int line = 0; line < 61; ++line) memory[line] = {32{8'ha5}};
        repeat (7) @(negedge clk);
        reset_n = 1;
    endtask

    task automatic upload(input int word_index);
        int lane;
        lane = word_index % 8;
        @(negedge clk);
        awaddr = 64'((word_index / 8) * 32);
        wstrb = 32'hf << (4 * lane);
        wdata = '0;
        for (int sub = 0; sub < 4; ++sub)
            wdata[32*lane+8*sub+:8] = word_index*4+sub < 1945 ? fixture[word_index*4+sub] : 8'hac;
        if (stored_corrupted && word_index == 274) wdata[32*lane+24+:8] ^= 8'h01;
        awvalid = 1;
        wvalid = 1;
        do @(posedge clk); while (!(awready && wready));
        @(negedge clk);
        awvalid = 0;
        wvalid = 0;
        do @(posedge clk); while (!bvalid);
        if (bresp != 0 || bid != 7'h7f) $fatal(1, "unexpected host BRESP");
    endtask

    task automatic download_line(input int line, input bit missing_final_word);
        @(negedge clk);
        araddr = 64'(line * 32);
        arvalid = 1;
        do @(posedge clk); while (!arready);
        @(negedge clk);
        arvalid = 0;
        repeat (line % 4) @(negedge clk);
        rready = 1;
        do @(posedge clk); while (!rvalid);
        if (rresp != 0 || rid != 0 || !rlast) $fatal(1, "unexpected codec read metadata");
        for (int lane = 0; lane < 32 && line*32+lane < 1945; ++lane) begin
            int offset;
            logic [7:0] source_byte, codec_byte;
            offset = line*32+lane;
            source_byte = missing_final_word && offset == 1944 ? 8'ha5 : fixture[offset];
            if (stored_corrupted && offset == 1099) source_byte ^= 8'h01;
            codec_byte = corrupted && offset == 1099 ? source_byte ^ 8'h01 : source_byte;
            if (rdata[lane*8+:8] != source_byte || codec_rdata[lane*8+:8] != codec_byte)
                $fatal(1, "data model differed at byte %d", offset);
        end
        @(negedge clk);
        rready = 0;
    endtask

    task automatic run_frame(input int scenario);
        int upload_words;
        boot();
        corrupted = scenario == 1;
        stored_corrupted = scenario == 6;
        model_status = scenario == 1 ? 8'h17 : 0;
        model_bytes = scenario == 3 ? 17'd1944 : 17'd1945;
        upload_words = scenario == 4 ? 486 : 487;
        for (int word_index = 0; word_index < upload_words; ++word_index) upload(word_index);
        if (scenario == 2) upload(7);

        @(negedge clk);
        command = '0;
        command.input_length = 32'(model_bytes);
        command.output_address = 64'hb40000;
        command.tag = {32'd8, 32'd5, 32'd0};
        command_take = 1;
        begin_au = 1;
        @(negedge clk);
        command_take = 0;
        begin_au = 0;
        for (int line = 0; line < 61; ++line) download_line(line, scenario == 4);
        end_au = 1;
        result = '0;
        result.tag = scenario == 5 ? {32'd8, 32'd4, 32'd0} : command.tag;
        result.status = scenario == 1 ? 8'h97 : 0;
        result.output_length = scenario == 1 ? 0 : 32'd3149811;
        terminal = 1;
        @(negedge clk);
        end_au = 0;
        terminal = 0;
        repeat (8) @(negedge clk);
        if (writes != upload_words + int'(scenario == 2) || native_reads != writes + 61 || delivered != 61)
            $fatal(1, "passive taps changed memory progress");

        for (int address = 0; address < 44; address++) begin
            $display("P8_FIRST_AU %0d 21 %02x %08x", scenario, address, batch.first_au_trace.csr[address]);
            $display("P8_FIRST_AU %0d 22 %02x %08x", scenario, address, decoder_csrs[address]);
        end
        for (int address = 0; address < 8; address++)
            $display("P8_FIRST_AU %0d 23 %02x %08x", scenario, address, tag_trace.csr[address]);
    endtask

    initial begin
        $readmemh("fixture.hex", fixture);
        for (int scenario = 0; scenario < 7; scenario++) run_frame(scenario);
        $display("P8_FIRST_AU_NATIVE_MODEL_PASS");
        $finish;
    end
    initial begin
        #8000000;
        $fatal(1, "native diagnostic model timed out");
    end
endmodule
