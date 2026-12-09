`timescale 1ns/1ps

// One Annex B NAL. The byte input is RBSP and includes trailing bits.
module avc_annexb_nal (
    input logic clk, reset,
    input logic start_valid,
    output logic start_ready,
    input logic [7:0] nal_header,
    input logic in_valid, in_last,
    output logic in_ready,
    input logic [7:0] in_data,
    output logic out_valid, out_last,
    input logic out_ready,
    output logic [7:0] out_data
);
    typedef enum logic [1:0] {IDLE, HEADER, RBSP} state_t;
    state_t state;
    logic [2:0] prefix_index;
    logic [1:0] zeros;
    logic [7:0] header;
    logic insert_escape;

    assign start_ready = state == IDLE;
    assign insert_escape = state == RBSP && in_valid && zeros == 2 && in_data < 4;
    assign in_ready = state == RBSP && out_ready && !insert_escape;
    assign out_valid = state == HEADER || (state == RBSP && in_valid);
    assign out_last = state == RBSP && in_valid && in_last && !insert_escape;

    always_comb begin
        case (state)
            HEADER: begin
                case (prefix_index)
                    3'd3: out_data = 8'h01;
                    3'd4: out_data = header;
                    default: out_data = 0;
                endcase
            end
            RBSP: out_data = insert_escape ? 8'h03 : in_data;
            default: out_data = 0;
        endcase
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            zeros <= 0;
            prefix_index <= 0;
            header <= 0;
        end else case (state)
            IDLE: if (start_valid) begin
                header <= nal_header;
                prefix_index <= 0;
                zeros <= 0;
                state <= HEADER;
            end
            HEADER: if (out_ready) begin
                if (prefix_index == 4) state <= RBSP;
                else prefix_index <= prefix_index + 1'b1;
            end
            RBSP: if (out_valid && out_ready) begin
                zeros <= !insert_escape && in_data == 0 ? zeros + 1'b1 : 2'd0;
                if (out_last) state <= IDLE;
            end
            default: state <= IDLE;
        endcase
    end
endmodule
