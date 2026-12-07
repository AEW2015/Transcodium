module pio_emif_bfm #(
    parameter int DATA_WIDTH = 256,
    parameter int ADDR_WIDTH = 25,
    parameter logic [255:0] OUTPUT_DATA = 256'h01234567_08090a0b_10203040_50607080
) (
    input  logic clk,
    input  logic read_request,
    input  logic write_request,
    input  logic [ADDR_WIDTH-1:0] address,
    input  logic [DATA_WIDTH-1:0] write_data,
    input  logic [DATA_WIDTH/8-1:0] byte_enable,
    output logic ready,
    output logic read_valid = 0,
    output logic [DATA_WIDTH-1:0] read_data = 0,
    output logic [DATA_WIDTH-1:0] stored_input = 0
);
    localparam int ADDRESS_SHIFT = $clog2(DATA_WIDTH / 8);
    localparam logic [ADDR_WIDTH-1:0] OUTPUT_WORD = ADDR_WIDTH'(64'h00b4_0000 >> ADDRESS_SHIFT);
    logic [2:0] cycle = 0, read_wait = 0;
    logic [ADDR_WIDTH-1:0] captured_address;
    assign ready = cycle[1:0] == 2'b11;

    always @(posedge clk) begin
        cycle <= cycle + 1'b1;
        read_valid <= read_wait == 1;
        if (write_request && ready) begin
            if (address != 0)
                $fatal(1, "unexpected host write address %h", address);
            for (int lane = 0; lane < DATA_WIDTH / 8; lane++)
                if (byte_enable[lane])
                    stored_input[lane*8 +:8] <= write_data[lane*8 +:8];
        end
        if (read_request && ready) begin
            if (address != 0 && address != OUTPUT_WORD)
                $fatal(1, "unexpected host read address %h", address);
            if (read_wait != 0)
                $fatal(1, "multiple pending reads in PIO regression");
            read_wait <= 4;
            captured_address <= address;
        end else if (read_wait != 0) begin
            read_wait <= read_wait - 1'b1;
        end
        if (read_wait == 1)
            read_data <= captured_address == 0 ? stored_input : DATA_WIDTH'(OUTPUT_DATA);
    end
endmodule
