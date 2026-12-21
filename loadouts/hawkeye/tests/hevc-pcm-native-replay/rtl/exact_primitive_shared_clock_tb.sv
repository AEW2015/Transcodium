`timescale 1ns/1ps
module exact_primitive_tb;
    localparam side = 0;
    logic clk = 0;
    logic reset, pending_valid, pending_bottom, row_capture;
    logic [6:0] pending_address, read_address;
    logic [1:0] read_octet;
    logic [3:0][7:0] write_stripe;
    wire [7:0] row_byte;
    always #2.5 clk = !clk;
            altsyncram #(
                .intended_device_family("Arria 10"), .lpm_type("altsyncram"),
                .operation_mode("DUAL_PORT"), .ram_block_type("M20K"),
                .width_a(32), .widthad_a(7), .numwords_a(128), .width_byteena_a(1),
                .width_b(8), .widthad_b(9), .numwords_b(512),
                .address_reg_b("CLOCK0"), .rdcontrol_reg_b("CLOCK0"),
                .outdata_reg_b("UNREGISTERED"),
                .clock_enable_input_a("BYPASS"), .clock_enable_input_b("BYPASS"),
                .clock_enable_output_b("BYPASS"),
                .read_during_write_mode_mixed_ports("DONT_CARE"),
                .power_up_uninitialized("TRUE")
            ) row_memory (
                .clock0(clk),
                .address_a(pending_address), .data_a(write_stripe), .byteena_a(1'b1),
                .wren_a(!reset && pending_valid && pending_bottom == (side == 1)),
                .address_b({read_address, read_octet}), .rden_b(row_capture), .q_b(row_byte)
            );

    function automatic logic [7:0] sample(input integer row, input integer lane);
        return 8'(row*29 + lane*67 + (row>>3));
    endfunction

    task automatic write_row(input integer address, input logic cancel, input logic other_side);
        pending_address = 7'(address);
        for (int lane = 0; lane < 4; lane++)
            write_stripe[lane] = sample(address, lane) ^ ((cancel || other_side) ? 8'hff : 8'h00);
        pending_valid = 1;
        pending_bottom = other_side;
        reset = cancel;
    endtask

    initial begin : test
        logic [7:0] held;
        reset = 0;
        pending_valid = 0;
        pending_bottom = 0;
        row_capture = 0;
        pending_address = 0;
        read_address = 0;
        read_octet = 0;
        write_stripe = 0;
        for (int row=0; row<128; row++) begin
            @(negedge clk);
            write_row(row, 0, 0);
        end
        // Attempts to overwrite live memory on a canceled return or on the
        // wrong side must leave the original byte values untouched.
        @(negedge clk);
        write_row(23, 1, 0);
        @(negedge clk);
        write_row(44, 0, 1);
        for (int index=0; index<512; index++) begin
            int read_index, row, lane, other_bank_row;
            read_index = (index * 173) & 511;
            row = read_index >> 2;
            lane = read_index & 3;
            other_bank_row = row ^ 64;
            @(negedge clk);
            read_address = 7'(row);
            read_octet = 2'(lane);
            row_capture = 1;
            write_row(other_bank_row, 0, 0);
            @(posedge clk);
            #1;
            if (row_byte !== sample(row, lane))
                $fatal(1, "read/cadence mismatch row=%0d lane=%0d data=%h expected=%h", row, lane, row_byte, sample(row,lane));
            held = row_byte;
            if (index % 17 == 0) begin
                @(negedge clk);
                read_address = 7'(other_bank_row);
                read_octet = 2'(lane ^ 1);
                row_capture = 0;
                write_row(other_bank_row, 0, 0);
                @(posedge clk);
                #1;
                if (row_byte !== held) $fatal(1, "stalled read output changed, was %h, now %h", held, row_byte);
            end
        end
        $display("P8_PRIMITIVE_EXACT_PASS octets=512 simultaneous_disjoint_rw=512 stalled_reads=31 reset_and_side_cancel=2");
        $finish;
    end
endmodule
