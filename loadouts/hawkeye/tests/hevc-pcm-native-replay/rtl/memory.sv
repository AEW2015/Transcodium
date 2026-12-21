// Ordered 256-bit native DDR BFM. Reads return 60 memory edges after
// acceptance and observe writes posted at least 16 memory edges earlier.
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
    logic [255:0] words [1572864];
    logic [20:0] read_address [64], write_address [16];
    logic [255:0] queued_data [16];
    logic [31:0] queued_keep [16];
    logic [59:0] pending_read = 0;
    logic [15:0] pending_write = 0;
    logic [5:0] read_count = 0;
    int unsigned cycle = 0;
    logic stalled = 0;
    logic [321:0] saved_command;
    wire [321:0] offered_command = {read_request,write_request,address,burstcount,
                                    write_request ? write_data : 256'd0,byte_enable};

    assign ready = !reset && read_count < 24 && cycle % 13 != 5;
    assign read_valid = pending_read[59];
    assign read_data = read_valid ? words[read_address[6'(cycle - 60)]] : 0;

    initial begin
        for (int slot = 0; slot < 2; slot++)
            for (int seq = 0; seq < $size(input_bytes); seq++)
                words[(4194304*slot+input_bytes[seq])/32] = {32{8'ha5}};
    end

    always @(posedge clk) begin
        if (reset) begin
            cycle <= 0;
            pending_read <= 0;
            pending_write <= 0;
            read_count <= 0;
            stalled <= 0;
        end else begin
            cycle <= cycle + 1;
            if (stalled && saved_command != offered_command)
                $fatal(1,"native command changed during waitrequest");
            stalled <= (read_request || write_request) && !ready;
            saved_command <= offered_command;
            pending_read <= {pending_read[58:0], read_request && ready};
            pending_write <= {pending_write[14:0], write_request && ready};
            if ((read_request || write_request) && ready &&
                (address >= 25'h180000 || burstcount != 1 || (read_request && write_request)))
                $fatal(1,"Bank A command escaped the native aperture or one-beat contract");
            case ({read_request && ready, read_valid})
                2'b10: read_count <= read_count + 1'b1;
                2'b01: read_count <= read_count - 1'b1;
                default: ;
            endcase
            if (read_request && ready) read_address[6'(cycle)] <= address[20:0];
            if (pending_write[15]) begin
                for (int byte_index = 0; byte_index < 32; byte_index++)
                    if (queued_keep[4'(cycle)][byte_index])
                        words[write_address[4'(cycle)]][8*byte_index +: 8] <= queued_data[4'(cycle)][8*byte_index +: 8];
            end
            if (write_request && ready) begin
                write_address[4'(cycle)] <= address[20:0];
                queued_data[4'(cycle)] <= write_data;
                queued_keep[4'(cycle)] <= byte_enable;
            end
        end
    end
endmodule
