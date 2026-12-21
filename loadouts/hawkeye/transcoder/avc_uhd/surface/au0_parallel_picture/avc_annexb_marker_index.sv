// Index Annex B start codes in resident compressed data. A bit at position i
// identifies the 01 byte, with prefix4 identifying at least three preceding
// zeros. The lane parser still owns NAL parsing and emulation prevention.
module avc_annexb_marker_index (
    input logic clk, reset,
    input logic input_valid,
    output logic input_ready,
    input logic [255:0] input_data,
    input logic [5:0] input_count,
    input logic input_last,
    output logic output_valid,
    input logic output_ready,
    output logic [31:0] output_offset,
    output logic [31:0] output_prefix,
    output logic [31:0] output_prefix4,
    output logic [5:0] output_count,
    output logic output_last
);
    logic [31:0] next_offset, word_offset;
    logic [2:0] history, word_history;
    logic [30:0] word_zero;
    logic [31:0] word_one;
    logic [5:0] word_count;
    logic word_valid, word_last;
    logic advance_output;
    logic [31:0] zeros, ones, prefix, prefix4;
    logic [33:0] earlier_zero;

    assign advance_output = !output_valid || output_ready;
    assign input_ready = !reset && (!word_valid || advance_output);
    assign earlier_zero = {word_zero, word_history};

    for (genvar i = 0; i < 32; ++i) begin : position
        assign zeros[i] = input_data[8*i +: 8] == 8'h00;
        assign ones[i] = input_data[8*i +: 8] == 8'h01;
        assign prefix[i] = word_count > 6'(i) && word_one[i] && (&earlier_zero[i+1 +: 2]);
        assign prefix4[i] = prefix[i] && earlier_zero[i];
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            history <= 0;
            next_offset <= 0;
            word_valid <= 0;
            output_valid <= 0;
        end else begin
            if (advance_output) begin
                output_valid <= word_valid;
                if (word_valid) begin
                    output_offset <= word_offset;
                    output_prefix <= prefix;
                    output_prefix4 <= prefix4;
                    output_count <= word_count;
                    output_last <= word_last;
                end
            end
            if (input_ready) begin
                word_valid <= input_valid;
                if (input_valid) begin
                    word_offset <= next_offset;
                    word_history <= history;
                    word_zero <= zeros[30:0];
                    word_one <= ones;
                    word_count <= input_count;
                    word_last <= input_last;
                    if (input_last) begin
                        history <= 0;
                        next_offset <= 0;
                    end else begin
                        next_offset <= next_offset + 32'(input_count);
                        case (input_count)
                            0: ;
                            1: history <= {zeros[0], history[2:1]};
                            2: history <= {zeros[1:0], history[2]};
                            default: history <= zeros[input_count-3 +: 3];
                        endcase
                    end
                end
            end
        end
    end

    assert property (@(posedge clk) disable iff (reset) input_valid && input_ready |-> input_count <= 32);
    assert property (@(posedge clk) disable iff (reset)
        output_valid && !output_ready |=> output_valid &&
        $stable({output_offset, output_prefix, output_prefix4, output_count, output_last}));
endmodule
