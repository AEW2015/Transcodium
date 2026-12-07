// SPDX-License-Identifier: 0BSD
// One word crosses at a time. The source holds it until the destination
// consumes its registered copy and returns the acknowledgement.
module avant_usb_mailbox #(parameter int WIDTH = 33) (
    input wire wclk, wrst, wvalid,
    output wire wready,
    input wire [WIDTH-1:0] wdata,
    input wire rclk, rrst, rready,
    output logic rvalid,
    output logic [WIDTH-1:0] rdata
);
    logic request, acknowledged;
    (* syn_preserve = 1 *) logic [WIDTH-1:0] held;
    (* syn_preserve = 1, async_reg = "true" *) logic [1:0] req_sync, ack_sync;

    assign wready = ack_sync[1] == request;
    always_ff @(posedge wclk or posedge wrst) begin
        if (wrst) begin
            request <= 0;
            ack_sync <= 0;
        end else begin
            ack_sync <= {ack_sync[0], acknowledged};
            if (wvalid && wready) request <= !request;
        end
    end
    always_ff @(posedge wclk) begin
        if (!wrst && wvalid && wready) held <= wdata;
    end

    always_ff @(posedge rclk or posedge rrst) begin
        if (rrst) begin
            req_sync <= 0;
            acknowledged <= 0;
            rvalid <= 0;
        end else begin
            req_sync <= {req_sync[0], request};
            if (!rvalid && req_sync[1] != acknowledged) rvalid <= 1;
            if (rvalid && rready) begin
                acknowledged <= req_sync[1];
                rvalid <= 0;
            end
        end
    end
    always_ff @(posedge rclk) begin
        if (!rrst && !rvalid && req_sync[1] != acknowledged) rdata <= held;
    end
endmodule
