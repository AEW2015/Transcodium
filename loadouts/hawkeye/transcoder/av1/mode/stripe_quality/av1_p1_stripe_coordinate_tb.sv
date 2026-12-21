`timescale 1ns/1ns

module av1_p1_stripe_coordinate_tb;
    bit clk = 0;
    always #1 clk = ~clk;
    logic [1:0] done = 0;

    for (genvar tile = 0; tile < 2; ++tile) begin : cases
        logic rst = 1, frame_start = 0;
        logic [4:0] block_x = 0;
        logic [5:0] block_y = 0;
        logic [2:0] pixel_ready, old_pixel_valid, new_pixel_valid;
        logic [31:0] old_samples[3], new_samples[3];
        logic old_req_valid, new_req_valid, req_ready, pending, rsp_valid;
        logic old_rsp_ready, new_rsp_ready;
        logic [21:0] old_address, new_address;
        logic [18:0] coordinates, held_coordinates;
        logic [4:0] stripe, column;
        logic uv, held;
        logic [5:0] row;
        logic [1:0] word;
        logic [63:0] rsp_data;
        logic [31:0] random_bits;
        int accepted[3];
        int requests, held_requests;
        int visible, rebuilt, stride, base, first_offset, end_offset;
        logic live, next_stripe;

        assign req_ready = !frame_start && !pending && random_bits[2];
        assign rsp_valid = pending && (random_bits[5] || random_bits[7]);
        assign pixel_ready = {random_bits[11] || random_bits[13],
                              random_bits[17] || random_bits[19],
                              random_bits[21] || random_bits[23]};
        assign {stripe, uv, row, column, word} = coordinates;

        av1_camera_nv12_source_control #(.RIGHT_TILE(tile != 0)) reference (
            .clk, .rst, .frame_start, .block_x, .block_y, .pixel_ready,
            .pixel_valid(old_pixel_valid), .samples(old_samples),
            .req_valid(old_req_valid), .req_ready, .req_address(old_address),
            .rsp_valid, .rsp_ready(old_rsp_ready), .rsp_data
        );
        av1_camera_nv12_source #(.RIGHT_TILE(tile != 0)) candidate (
            .clk, .rst, .frame_start, .block_x, .block_y, .pixel_ready,
            .pixel_valid(new_pixel_valid), .samples(new_samples),
            .req_valid(new_req_valid), .req_ready, .req_address(new_address), .req_coordinates(coordinates),
            .rsp_valid, .rsp_ready(new_rsp_ready), .rsp_data
        );

        always @(posedge clk) begin
            if (rst || frame_start) begin
                accepted <= '{default: 0};
                requests <= 0;
                held_requests <= 0;
                held <= 0;
                pending <= 0;
                random_bits <= 32'hb3421813 ^ (32'(tile) << 3);
            end else begin
                random_bits <= {random_bits[30:0],
                                random_bits[31] ^ random_bits[21] ^ random_bits[1] ^ random_bits[0]};
                if ({new_req_valid, new_rsp_ready, new_pixel_valid} !== {old_req_valid, old_rsp_ready, old_pixel_valid})
                    $fatal(1, "tile %0d changed source handshakes", tile);
                for (int plane = 0; plane < 3; ++plane) begin
                    if (old_pixel_valid[plane] && new_samples[plane] !== old_samples[plane])
                        $fatal(1, "tile %0d changed returned pixel samples", tile);
                    if (old_pixel_valid[plane] && pixel_ready[plane])
                        accepted[plane] <= accepted[plane] + 1;
                end
                if (held && (!new_req_valid || coordinates !== held_coordinates))
                    $fatal(1, "tile %0d changed held request coordinates", tile);
                held <= new_req_valid && !req_ready;
                if (new_req_valid && !req_ready) begin
                    held_coordinates <= coordinates;
                    held_requests <= held_requests + 1;
                end
                if (old_req_valid) begin
                    visible = stripe == 16 ? (uv ? 27 : 55) : (uv ? 31 : 63);
                    stride = uv ? 61440 : 122880;
                    base = uv ? 2073600 : 0;
                    rebuilt = base + int'(stripe) * stride + (int'(row) <= visible ? int'(row) : visible) * 1920 +
                              (tile == 0 ? 0 : 960) + int'(column) * 32 + int'(word) * 8;
                    if (new_address !== old_address || rebuilt != int'(old_address) || column >= 30)
                        $fatal(1, "tile %0d changed visible address at block %0d,%0d", tile, block_x, block_y);
                    for (int resident = 0; resident <= 16; ++resident) begin
                        first_offset = base + resident * stride;
                        end_offset = resident == 16 ? (uv ? 3110400 : 2073600) : first_offset + stride;
                        live = int'(old_address) >= first_offset && int'(old_address) < end_offset;
                        next_stripe = !live && int'(old_address) >= end_offset && int'(old_address) < end_offset + stride;
                        if ((int'(stripe) == resident) != live ||
                            ((resident < 16) && (int'(stripe) == resident + 1)) != next_stripe)
                            $fatal(1, "tile %0d changed stripe readiness or retirement", tile);
                    end
                end
                if (old_req_valid && req_ready) begin
                    requests <= requests + 1;
                    pending <= 1;
                    rsp_data <= {32'(old_address) ^ 32'h1170ad17, 32'(old_address) ^ 32'h58050327};
                end else if (rsp_valid && old_rsp_ready) begin
                    pending <= 0;
                end
            end
        end

        initial begin
            repeat (3) @(negedge clk);
            rst = 0;
            frame_start = 1;
            @(negedge clk);
            frame_start = 0;
            for (int y = 0; y < 34; ++y) begin
                for (int x = 0; x < 30; ++x) begin
                    block_y = 6'(y);
                    block_x = 5'(x);
                    wait (accepted[0] == (y*30+x+1)*256 && accepted[1] == (y*30+x+1)*64 &&
                          accepted[2] == (y*30+x+1)*64);
                    @(negedge clk);
                end
            end
            if (requests != 261120 || held_requests == 0 || pending)
                $fatal(1, "tile %0d incomplete request or stall coverage", tile);
            $display("coordinate_tile=%0d requests=%0d held_cycles=%0d luma=%0d cb=%0d cr=%0d",
                      tile, requests, held_requests, accepted[0], accepted[1], accepted[2]);
            done[tile] = 1;
        end
    end

    initial begin
        wait (&done);
        $finish;
    end

    initial begin
        #10000000;
        $fatal(1, "coordinate source test timed out");
    end
endmodule
