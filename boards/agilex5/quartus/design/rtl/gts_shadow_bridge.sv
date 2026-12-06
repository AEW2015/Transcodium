// SPDX-License-Identifier: MIT
// Coalesce control-shadow events into a stable eight-bit handshake snapshot.
// src_bundle remains unchanged until the destination acknowledges its capture.
module gts_shadow_bridge (
    input wire src_clk, src_rst, shadow_valid,
    input wire [39:0] shadow_data,
    input wire dst_clk, dst_rst,
    output reg out_valid,
    output wire [39:0] out_data
);
    // These are stable handshake data, not bitwise synchronizer chains.
    // Match the distinction made by the vendor ipm_cdc_bus_sync macro.
    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION OFF" *)
    reg [7:0] latest, src_bundle, dst_bundle;
    reg pending, request, acknowledge;
    wire req_sync, ack_sync;
    wire update_pf0 = shadow_valid && shadow_data[2:0] == 0 && !shadow_data[14];
    wire [7:0] fields = {shadow_data[37:35],shadow_data[34:32],shadow_data[23],shadow_data[20]};
    fim_resync #(.SYNC_CHAIN_LENGTH(3),.WIDTH(1),.INIT_VALUE(0),.NO_CUT(0))
        u_req (.clk(dst_clk),.reset(dst_rst),.d(request),.q(req_sync));
    fim_resync #(.SYNC_CHAIN_LENGTH(3),.WIDTH(1),.INIT_VALUE(0),.NO_CUT(0))
        u_ack (.clk(src_clk),.reset(src_rst),.d(acknowledge),.q(ack_sync));
    assign out_data = {2'b0,dst_bundle[7:5],dst_bundle[4:2],8'b0,dst_bundle[1],2'b0,dst_bundle[0],20'b0};
    always @(posedge src_clk) begin
        if (src_rst) begin latest <= 0; src_bundle <= 0; pending <= 0; request <= 0; end
        else begin
            if (update_pf0) latest <= fields;
            if (request == ack_sync && (pending || update_pf0)) begin
                src_bundle <= update_pf0 ? fields : latest;
                request <= ~request;
                pending <= 0;
            end else if (update_pf0) pending <= 1;
        end
    end
    always @(posedge dst_clk) begin
        if (dst_rst) begin acknowledge <= 0; out_valid <= 0; dst_bundle <= 0; end
        else begin
            out_valid <= 0;
            if (req_sync != acknowledge) begin
                dst_bundle <= src_bundle;
                acknowledge <= req_sync;
                out_valid <= 1;
            end
        end
    end
endmodule
