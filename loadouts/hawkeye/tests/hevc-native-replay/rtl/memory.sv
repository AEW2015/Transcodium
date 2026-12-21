module two_slot_payload_emif_bfm (
    input logic clk, reset,
    input logic read_request, write_request,
    input logic [24:0] address,
    input logic [6:0] burstcount,
    input logic [255:0] write_data,
    input logic [31:0] byte_enable,
    output logic ready, read_valid,
    output logic [255:0] read_data
);
    `include "fixed_hevc_fixture.svh"
    // 48 MiB private aperture and 60 memory cycles (300 ns) read delay.
    logic [255:0] words [1572864];
    logic [255:0] scheduled_reads [64];
    logic [59:0] pending_read = 0;
    int unsigned cycle = 0;

    assign ready = !reset && (cycle % 5 != 0);
    assign read_valid = pending_read[59];
    assign read_data = scheduled_reads[6'(cycle - 60)];

    initial begin
        // Guard the high bytes of each possible tail in both packet slots.
        for (int slot = 0; slot < 2; slot++)
            for (int sequence_id = 0; sequence_id < 24; sequence_id++)
                words[(4194304*slot+input_bytes[sequence_id])/32] = {32{8'ha5}};
    end

    always @(posedge clk) begin
        if (reset) begin
            cycle <= 0;
            pending_read <= 0;
        end else begin
            cycle <= cycle + 1;
            pending_read <= {pending_read[58:0], read_request && ready};
            if ((read_request || write_request) && ready && (address >= 25'h180000 || burstcount != 1))
                $fatal(1, "Bank A command escaped the modeled private aperture: %h", address);
            if (read_request && ready) scheduled_reads[6'(cycle)] <= words[address[20:0]];
            if (write_request && ready)
                for (int byte_index = 0; byte_index < 32; byte_index++)
                    if (byte_enable[byte_index])
                        words[address[20:0]][8*byte_index +: 8] <= write_data[8*byte_index +: 8];
        end
    end
endmodule
