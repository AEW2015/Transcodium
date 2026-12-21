// Keep two adjacent 32-row swaths resident per bank, with a separate store per tile.
module av1_camera_stripe_buffer (
    input logic clk, rst,
    input logic fill_valid,
    output logic fill_ready,
    input logic fill_slot, fill_bank,
    input logic [31:0] fill_lease,
    input logic [4:0] fill_stripe,
    input logic [32:0] fill_y, fill_uv,
    output logic fill_done_valid,
    input logic fill_done_ready,
    output logic fill_done_slot, fill_done_bank,
    output logic [31:0] fill_done_lease,
    output logic [4:0] fill_done_stripe,
    output logic [1:0] fill_done_status,

    input logic serve_start_valid,
    output logic serve_start_ready,
    input logic serve_start_slot, serve_start_bank,
    input logic [31:0] serve_start_lease,
    input logic [4:0] serve_start_stripe,
    input logic serve_finish_valid,
    output logic serve_finish_ready,
    output logic retired_valid,
    input logic retired_ready,
    output logic retired_slot, retired_bank,
    output logic [31:0] retired_lease,
    output logic [4:0] retired_stripe,

    input logic [1:0] req_valid, req_uv,
    output logic [1:0] req_ready,
    input logic [5:0] req_row[2],
    input logic [4:0] req_column[2],
    input logic [1:0] req_word[2],
    output logic [1:0] rsp_valid, rsp_error,
    input logic [1:0] rsp_ready,
    output logic [63:0] rsp_data[2],

    output logic arvalid,
    input logic arready,
    output logic [32:0] araddr,
    output logic [7:0] arlen,
    output logic [6:0] arid,
    input logic rvalid,
    output logic rready,
    input logic [255:0] rdata,
    input logic [6:0] rid,
    input logic [1:0] rresp,
    input logic rlast
);
    typedef struct packed {
        logic slot;
        logic [31:0] lease;
        logic [4:0] stripe;
    } stripe_tag_t;
    stripe_tag_t tags[2];
    logic [1:0] resident, read_fire, bad_read;
    logic reader_ready, serve_active;
    logic line_valid, line_bank, line_uv, line_tile;
    logic [5:0] line_row, line_column;
    logic [255:0] line_data, fetched[2][2];
    logic [11:0] write_address, read_address[2];
    logic [1:0] saved_word[2];

    function automatic logic [11:0] stripe_address(
        input logic chroma, input logic [5:0] row, input logic [4:0] column
    );
        return (chroma ? 12'd1920 : 12'd0) + (12'(row) << 5) - (12'(row) << 1) + 12'(column);
    endfunction

    assign fill_ready = reader_ready && !resident[fill_bank];
    assign serve_start_ready = !rst && !serve_active && !retired_valid && resident[serve_start_bank] &&
                               tags[serve_start_bank] == {serve_start_slot, serve_start_lease, serve_start_stripe};
    assign serve_finish_ready = !rst && serve_active && !(|rsp_valid);
    assign line_tile = line_column >= 30;
    assign write_address = stripe_address(line_uv, line_row, 5'(line_tile ? line_column - 6'd30 : line_column));

    av1_camera_stripe_reader reader (
        .clk, .rst, .cmd_valid(fill_valid && !resident[fill_bank]), .cmd_ready(reader_ready),
        .cmd_slot(fill_slot), .cmd_bank(fill_bank), .cmd_lease(fill_lease), .cmd_stripe(fill_stripe),
        .cmd_y(fill_y), .cmd_uv(fill_uv), .line_valid, .line_ready(1'b1), .line_bank, .line_uv,
        .line_row, .line_column, .line_data, .done_valid(fill_done_valid), .done_ready(fill_done_ready),
        .done_slot(fill_done_slot), .done_bank(fill_done_bank), .done_lease(fill_done_lease),
        .done_stripe(fill_done_stripe), .done_status(fill_done_status),
        .arvalid, .arready, .araddr, .arlen, .arid, .rvalid, .rready, .rdata, .rid, .rresp, .rlast
    );

    for (genvar tile = 0; tile < 2; ++tile) begin : tiles
        logic [5:0] visible_last, row;
        assign visible_last = retired_stripe == 16 ? (req_uv[tile] ? 6'd27 : 6'd55) :
                                                     (req_uv[tile] ? 6'd31 : 6'd63);
        assign row = req_row[tile] > visible_last ? visible_last : req_row[tile];
        assign read_address[tile] = stripe_address(req_uv[tile], row, req_column[tile]);
        assign bad_read[tile] = req_column[tile] >= 30 || (req_uv[tile] && req_row[tile] > 31);
        assign req_ready[tile] = !rst && serve_active && !serve_finish_valid &&
                                 (!rsp_valid[tile] || rsp_ready[tile]);
        assign read_fire[tile] = req_valid[tile] && req_ready[tile];
        assign rsp_data[tile] = rsp_error[tile] ? 64'd0 : fetched[retired_bank][tile][saved_word[tile]*64+:64];
        for (genvar bank = 0; bank < 2; ++bank) begin : banks
            logic [255:0] mem[0:2879];
            always_ff @(posedge clk) begin
                if (line_valid && line_bank == 1'(bank) && line_tile == 1'(tile))
                    mem[write_address] <= line_data;
                if (read_fire[tile] && !bad_read[tile] && retired_bank == 1'(bank))
                    fetched[bank][tile] <= mem[read_address[tile]];
            end
        end
        always_ff @(posedge clk) begin
            if (rst) begin
                rsp_valid[tile] <= 1'b0;
                rsp_error[tile] <= 1'b0;
            end else if (read_fire[tile]) begin
                rsp_valid[tile] <= 1'b1;
                rsp_error[tile] <= bad_read[tile];
                saved_word[tile] <= req_word[tile];
            end else if (rsp_ready[tile]) begin
                rsp_valid[tile] <= 1'b0;
            end
        end
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            resident <= '0;
            serve_active <= 1'b0;
            retired_valid <= 1'b0;
        end else begin
            if (fill_done_valid && fill_done_ready && fill_done_status == 0) begin
                resident[fill_done_bank] <= 1'b1;
                tags[fill_done_bank] <= {fill_done_slot, fill_done_lease, fill_done_stripe};
            end
            if (serve_start_valid && serve_start_ready) begin
                serve_active <= 1'b1;
                retired_slot <= serve_start_slot;
                retired_bank <= serve_start_bank;
                retired_lease <= serve_start_lease;
                retired_stripe <= serve_start_stripe;
            end
            if (serve_finish_valid && serve_finish_ready) begin
                serve_active <= 1'b0;
                retired_valid <= 1'b1;
            end
            if (retired_valid && retired_ready) begin
                resident[retired_bank] <= 1'b0;
                retired_valid <= 1'b0;
            end
        end
    end
endmodule
