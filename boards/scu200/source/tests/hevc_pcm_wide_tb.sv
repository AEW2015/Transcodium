`timescale 1ns/1ps
`ifndef CAPACITY
`define CAPACITY 4194304
`endif
module hevc_pcm_wide_tb;
  logic clk=0; always #5 clk=~clk;
  logic reset=1, start_valid=0, start_ready;
  logic req, fetch_ready, fetch_valid, fetch_last;
  logic [6:0] row;
  logic [4:0] lines;
  logic [31:0] fetch_word;
  logic valid, last, ready, fence_ready, abort_valid, report_valid, report_good;
  logic [15:0] data;
  logic [1:0] keep;
  int count=0, limit=0, cycle=0, fd;
  logic sending=0;
  logic [31:0] rng=32'h12345678;
  assign fetch_valid = sending;
  assign fetch_last = sending && count == limit-1;
  // Includes long zero runs, escape-trigger values and nonzero bytes.
  assign fetch_word = (count % 7 < 4) ? 32'h00000000 :
                      (count % 7 == 4) ? 32'h03020100 : (32'h8ac63100 ^ count);
  assign ready = rng[2] | rng[5];
`ifdef WIDE
  hevc_pcm_full_encode_wide #(.RESULT_BYTES(`CAPACITY)) dut (
    .beat_valid(valid), .beat_ready(ready), .beat_data(data), .beat_keep(keep), .beat_last(last),
`else
  hevc_pcm_full_encode #(.RESULT_BYTES(`CAPACITY)) dut (
    .byte_valid(valid), .byte_ready(ready), .byte_data(data[7:0]), .byte_last(last),
`endif
    .clk, .reset, .start_valid, .start_ready, .start_slot(1'b0), .start_tag(32'h12345678),
    .fetch_req_valid(req), .fetch_req_ready(1'b1), .fetch_slot(), .fetch_row(row), .fetch_y_lines(lines),
    .fetch_valid, .fetch_ready, .fetch_word, .fetch_last, .fetch_error(1'b0),
    .output_fence_valid(1'b1), .output_fence_good(1'b1), .output_fence_ready(fence_ready),
    .cancel(1'b0), .abort_valid, .abort_ready(1'b1), .report_valid, .report_good,
    .report_slot(), .report_tag(), .report_ready(1'b1));
`ifndef WIDE
  assign keep=1;
`endif
  initial begin
`ifdef WIDE
    fd=$fopen("wide.bin","wb");
`else
    fd=$fopen("byte.bin","wb");
`endif
    repeat (3) @(negedge clk); reset=0;
    @(negedge clk); start_valid=1;
    @(negedge clk); start_valid=0;
  end
  always @(posedge clk) begin
    if (!reset) begin
      cycle <= cycle+1;
      rng <= {rng[30:0],rng[31]^rng[21]^rng[1]^rng[0]};
      if (req) begin sending<=1; count<=0; limit <= (int'(lines)*720); end
      if (fetch_valid && fetch_ready) begin
        count<=count+1;
        if (fetch_last) sending<=0;
      end
      if (valid && ready) begin
        $fwrite(fd,"%c",data[7:0]);
        if (keep[1]) $fwrite(fd,"%c",data[15:8]);
      end
      if (abort_valid && `CAPACITY == 4194304) $fatal(1,"unexpected abort");
      if (report_valid) begin
        if (report_good != (`CAPACITY == 4194304)) $fatal(1,"incorrect report status");
        $fclose(fd); $display("PASS cycle=%0d",cycle); $finish;
      end
      if (cycle > 12000000) $fatal(1,"timeout");
    end
  end
endmodule
