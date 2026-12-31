// Trial window only. The owning shell must select this private capability.
module private_bar_select (
    input logic private_mode,
    input logic [11:0] bar_offset,
    input logic bar_write,
    input logic [31:0] legacy_read_data, private_read_data,
    output logic private_select, private_aligned, legacy_c2h_enable, legacy_write,
    output logic [5:0] private_word,
    output logic [31:0] read_data
);
    assign private_select=private_mode && bar_offset>=12'h500 && bar_offset<12'h580;
    assign private_aligned=bar_offset[2:0]==0;
    assign legacy_c2h_enable=!private_mode;
    assign private_word={2'b00,bar_offset[6:3]};
    assign legacy_write=bar_write && !private_select &&
                       (legacy_c2h_enable || bar_offset<12'h480 || bar_offset>=12'h500);
    assign read_data=private_select ? private_read_data : legacy_read_data;
endmodule
