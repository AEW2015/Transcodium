// Six narrow serial stages share the same two products for all operations.
// Keep the transform type stable from the first input to the last output.
// Vectors are in natural order. Each vector may have input gaps, the output
// bursts are contiguous. No output backpressure. Synchronous active-high reset.
module su65_dct (
    input logic clk, reset, is16, inverse, cos12, in_valid,
    input logic signed [17:0] sample_in,
    output logic in_ready, out_valid,
    output logic signed [17:0] sample_out
);
    wire [6:0] valid_bus;
    wire signed [17:0] data_bus [0:6];
    assign in_ready = !reset;
    assign valid_bus[0] = in_valid;
    assign data_bus[0] = sample_in;
    for (genvar k=0; k<6; k++) begin : butterfly
        su65_dct_stage #(.STAGE(k)) u_stage (
            clk, reset, is16, inverse, cos12,
            valid_bus[k], data_bus[k], valid_bus[k+1], data_bus[k+1]
        );
    end
    assign out_valid = valid_bus[6];
    assign sample_out = data_bus[6];
endmodule

module su65_dct_stage #(parameter integer STAGE=0) (
    input logic clk, reset, is16, inverse, cos12, in_valid,
    input logic signed [17:0] sample_in,
    output logic out_valid,
    output logic signed [17:0] sample_out
);
    (* ram_style="distributed" *) logic signed [17:0] vectors [0:31];
    logic write_bank, read_bank;
    logic [3:0] write_idx, read_idx;
    logic [4:0] valid;
    wire [3:0] last = is16 ? 4'd15 : 4'd7;
    wire start_read = in_valid && write_idx == last;
    wire issue = start_read || (read_idx != 0);

    // Issue instruction zero while writing the last sample. The read of
    // that bank then finishes before its next write, even at II=1.
    always_ff @(posedge clk) begin
        if (in_valid) vectors[{write_bank,write_idx}] <= sample_in;
        if (reset) begin
            write_bank <= 0;
            write_idx <= 0;
            read_idx <= 0;
            valid <= 0;
        end else begin
            valid <= {valid[3:0],issue};
            if (in_valid) write_idx <= start_read ? 0 : write_idx + 1'b1;
            if (start_read) begin
                read_bank <= write_bank;
                write_bank <= ~write_bank;
            end
            if (issue) read_idx <= read_idx == last ? 0 : read_idx + 1'b1;
        end
    end
    assign out_valid = valid[4];

    // 64 entries per stage: 8 F8, 8 I8, 16 F16 Q13, 16 F16 Q12, 16 I16.
    wire [5:0] code = is16 ? {inverse || cos12, inverse || !cos12, read_idx}
                            : {2'b00,inverse,read_idx[2:0]};
    logic [38:0] op;
    // INSERT_INSTRUCTIONS

    logic signed [17:0] a, b;
    logic signed [14:0] ca, cb;
    logic [2:0] clip;
    (* use_dsp="yes" *) logic signed [32:0] pa, pb;
    logic signed [32:0] acc;
    wire signed [18:0] rounded = acc[31:13];
    always_ff @(posedge clk) begin
        a <= vectors[{read_bank,op[37:34]}];
        b <= vectors[{read_bank,op[33:30]}];
        ca <= op[29:15];
        cb <= op[14:0];
        clip <= {clip[1:0],op[38]};
        pa <= a * ca;
        pb <= b * cb;
        acc <= pa + pb + 33'sd4096;
        // Only inverse add/sub nodes saturate. All other nodes keep
        // the low 18 bits after rounding, exactly as in generated_dct.
        if (clip[2] && (rounded[18:15] != {4{rounded[15]}}))
            sample_out <= rounded[18] ? -18'sd32768 : 18'sd32767;
        else
            sample_out <= rounded[17:0];
    end
endmodule
