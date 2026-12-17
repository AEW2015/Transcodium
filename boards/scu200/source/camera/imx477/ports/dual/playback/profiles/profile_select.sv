`timescale 1ns/1ps
// A sustained, single-bit level. Only the first accepted planar word commits
// the synchronized request. All statistics and every plane use the same mode.
// The next picture can be an inter picture. Neither header nor reference
// format changes here. Do not reset the predictor or coder on a mode change.
module profile_select (
    input logic clk, reset, request_event, first_word,
    output logic active_event
);
    (* ASYNC_REG = "TRUE" *) logic sync_meta, sync_event;
    always_ff @(posedge clk) begin
        if (reset) begin
            sync_meta <= 1'b0;
            sync_event <= 1'b0;
            active_event <= 1'b0;
        end else begin
            sync_meta <= request_event;
            sync_event <= sync_meta;
            if (first_word) active_event <= sync_event;
        end
    end
endmodule
