// Experimental single-CTU dependency selector; no storage or datapath implied.
module p4v2_ctu_dag_scoreboard (
 input logic clk, reset,
 input logic start_valid, output logic start_ready, input logic [15:0] start_epoch,
 output logic issue_valid, input logic issue_ready, output logic [20:0] issue_tag,
 input logic retire_valid, input logic [20:0] retire_tag,
 output logic active, done, protocol_error
);
 logic [23:0] issued, retired;
 logic [15:0] epoch;
 logic held,found;
 logic [4:0] held_id,candidate;
 always_comb begin
  found=0; candidate=0;
        if (!found && !issued[8] && (retired & 24'h000000) == 24'h000000) begin found=1; candidate=5'd8; end
        if (!found && !issued[9] && (retired & 24'h000100) == 24'h000100) begin found=1; candidate=5'd9; end
        if (!found && !issued[10] && (retired & 24'h000100) == 24'h000100) begin found=1; candidate=5'd10; end
        if (!found && !issued[11] && (retired & 24'h000600) == 24'h000600) begin found=1; candidate=5'd11; end
        if (!found && !issued[12] && (retired & 24'h000200) == 24'h000200) begin found=1; candidate=5'd12; end
        if (!found && !issued[16] && (retired & 24'h000400) == 24'h000400) begin found=1; candidate=5'd16; end
        if (!found && !issued[13] && (retired & 24'h001000) == 24'h001000) begin found=1; candidate=5'd13; end
        if (!found && !issued[14] && (retired & 24'h001800) == 24'h001800) begin found=1; candidate=5'd14; end
        if (!found && !issued[17] && (retired & 24'h010800) == 24'h010800) begin found=1; candidate=5'd17; end
        if (!found && !issued[18] && (retired & 24'h010000) == 24'h010000) begin found=1; candidate=5'd18; end
        if (!found && !issued[0] && (retired & 24'h000000) == 24'h000000) begin found=1; candidate=5'd0; end
        if (!found && !issued[1] && (retired & 24'h000000) == 24'h000000) begin found=1; candidate=5'd1; end
        if (!found && !issued[15] && (retired & 24'h006000) == 24'h006000) begin found=1; candidate=5'd15; end
        if (!found && !issued[19] && (retired & 24'h060000) == 24'h060000) begin found=1; candidate=5'd19; end
        if (!found && !issued[20] && (retired & 24'h024000) == 24'h024000) begin found=1; candidate=5'd20; end
        if (!found && !issued[2] && (retired & 24'h000001) == 24'h000001) begin found=1; candidate=5'd2; end
        if (!found && !issued[3] && (retired & 24'h000002) == 24'h000002) begin found=1; candidate=5'd3; end
        if (!found && !issued[4] && (retired & 24'h000001) == 24'h000001) begin found=1; candidate=5'd4; end
        if (!found && !issued[5] && (retired & 24'h000002) == 24'h000002) begin found=1; candidate=5'd5; end
        if (!found && !issued[21] && (retired & 24'h108000) == 24'h108000) begin found=1; candidate=5'd21; end
        if (!found && !issued[22] && (retired & 24'h180000) == 24'h180000) begin found=1; candidate=5'd22; end
        if (!found && !issued[6] && (retired & 24'h000014) == 24'h000014) begin found=1; candidate=5'd6; end
        if (!found && !issued[7] && (retired & 24'h000028) == 24'h000028) begin found=1; candidate=5'd7; end
        if (!found && !issued[23] && (retired & 24'h600000) == 24'h600000) begin found=1; candidate=5'd23; end
 end
 assign start_ready=!reset && !active;
 assign issue_valid=!reset && active && (held || found);
 assign issue_tag={epoch,held ? held_id : candidate};
 always_ff @(posedge clk) begin
  if (reset) begin
   active<=0; done<=0; protocol_error<=0; epoch<=0; issued<=0; retired<=0; held<=0; held_id<=0;
  end else begin
   done<=0;
   if (start_valid && start_ready) begin
    active<=1; epoch<=start_epoch; issued<=0; retired<=0; held<=0; protocol_error<=0;
   end
   if (issue_valid) begin
    if (issue_ready) begin issued[issue_tag[4:0]]<=1; held<=0; end
    else if (!held) begin held<=1; held_id<=candidate; end
   end
   // Mismatched generation is stale and ignored; current generation must own its tag.
   if (retire_valid && active && retire_tag[20:5]==epoch) begin
    if (retire_tag[4:0]>=24 || !issued[retire_tag[4:0]] || retired[retire_tag[4:0]]) protocol_error<=1;
    else begin
     retired[retire_tag[4:0]]<=1;
     if ((retired | (24'b1 << retire_tag[4:0])) == 24'hffffff) begin active<=0; done<=1; held<=0; end
    end
   end
  end
 end
endmodule
