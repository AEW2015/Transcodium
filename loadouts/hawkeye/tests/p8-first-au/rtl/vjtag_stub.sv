module sld_virtual_jtag #(
    parameter sld_auto_instance_index = "NO",
    parameter int sld_instance_index = 0,
    parameter int sld_ir_width = 2
) (
    output wire tck, tdi, virtual_state_cdr, virtual_state_sdr, virtual_state_udr,
    input wire tdo,
    output wire [sld_ir_width-1:0] ir_in,
    input wire [sld_ir_width-1:0] ir_out
);
    assign {tck, tdi, virtual_state_cdr, virtual_state_sdr, virtual_state_udr, ir_in} = '0;
endmodule
