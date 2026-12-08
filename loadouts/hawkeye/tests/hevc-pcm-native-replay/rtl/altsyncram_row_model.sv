// Simulation model for the exact shared-clock row memory primitive instance.
// Quartus resolves the production altsyncram through its own library.
module altsyncram #(
    parameter intended_device_family = "Arria 10",
    parameter lpm_type = "altsyncram",
    parameter operation_mode = "DUAL_PORT",
    parameter ram_block_type = "M20K",
    parameter int width_a = 32,
    parameter int widthad_a = 7,
    parameter int numwords_a = 128,
    parameter int width_byteena_a = 1,
    parameter int width_b = 8,
    parameter int widthad_b = 9,
    parameter int numwords_b = 512,
    parameter address_reg_b = "CLOCK0",
    parameter rdcontrol_reg_b = "CLOCK0",
    parameter outdata_reg_b = "UNREGISTERED",
    parameter clock_enable_input_a = "BYPASS",
    parameter clock_enable_input_b = "BYPASS",
    parameter clock_enable_output_b = "BYPASS",
    parameter read_during_write_mode_mixed_ports = "DONT_CARE",
    parameter power_up_uninitialized = "TRUE"
) (
    input  logic clock0,
    input  logic [widthad_a-1:0] address_a,
    input  logic [width_a-1:0] data_a,
    input  logic [width_byteena_a-1:0] byteena_a,
    input  logic wren_a,
    input  logic [widthad_b-1:0] address_b,
    input  logic rden_b,
    output logic [width_b-1:0] q_b
);
    logic [31:0] words[0:127];

    initial begin
        if (intended_device_family != "Arria 10" || lpm_type != "altsyncram" ||
            operation_mode != "DUAL_PORT" || ram_block_type != "M20K" ||
            width_a != 32 || widthad_a != 7 || numwords_a != 128 || width_byteena_a != 1 ||
            width_b != 8 || widthad_b != 9 || numwords_b != 512 ||
            address_reg_b != "CLOCK0" || rdcontrol_reg_b != "CLOCK0" ||
            outdata_reg_b != "UNREGISTERED" || clock_enable_input_a != "BYPASS" ||
            clock_enable_input_b != "BYPASS" || clock_enable_output_b != "BYPASS" ||
            read_during_write_mode_mixed_ports != "DONT_CARE" || power_up_uninitialized != "TRUE")
            $fatal(1, "unexpected altsyncram row model parameters");
    end

    always_ff @(posedge clock0) begin
        if (wren_a && byteena_a[0])
            words[address_a] <= data_a;
        if (rden_b) begin
            if (wren_a && byteena_a[0] && address_a == address_b[8:2])
                $fatal(1, "row memory accessed the same physical row on both ports");
            q_b <= words[address_b[8:2]][8*address_b[1:0]+:8];
        end
    end
endmodule
