module avc_cabac_slice_feeder (
    input  logic         clk,
    input  logic         rst,

    // Connect successful VCL header events from avc_header_prefix.
    input  logic         event_valid,
    output logic         event_ready,
    input  logic [143:0] event_prefix,
    input  logic [4:0]   event_prefix_bytes,
    input  logic [4:0]   event_cabac_start_byte,
    input  logic         event_prefix_last,

    input  logic         slice_data_valid,
    output logic         slice_data_ready,
    input  logic [23:0]  slice_data,
    input  logic [1:0]   slice_data_count,
    input  logic         slice_data_last,
    input  logic         slice_data_error,

    output logic         start_valid,
    input  logic         start_ready,
    output logic         bit_valid,
    input  logic         bit_ready,
    output logic         bit_data,

    input  logic         slice_finish,
    output logic         slice_complete,
    output logic         source_exhausted,
    output logic         slice_error
);
    typedef enum logic [1:0] {IDLE, START, FEED, DRAIN} phase_t;

    phase_t phase;
    logic [143:0] prefix;
    logic [4:0]   prefix_left, prefix_index;
    logic [23:0]  group_data;
    logic [1:0]   group_left;
    logic [2:0]   bit_index;
    logic         last_seen;
    logic         from_prefix, bit_taken, group_retired;
    logic         data_taken, input_end, bad_prefix;

    assign event_ready = !rst && phase == IDLE;
    assign start_valid = !rst && phase == START;

    // The packed header window is newest-low. Remaining byte count selects its oldest byte.
    assign from_prefix = prefix_left != 0;
    assign prefix_index = prefix_left - 5'd1;
    assign bit_valid = !rst && phase == FEED && (from_prefix || group_left != 0);
    assign bit_data = from_prefix ? prefix[{prefix_index, bit_index}] : group_data[{2'b00, bit_index}];
    assign bit_taken = bit_valid && bit_ready;
    assign group_retired = bit_taken && !from_prefix && bit_index == 0 && group_left == 2'd1;

    assign slice_data_ready = !rst && !last_seen && phase != IDLE &&
                              (phase == DRAIN || group_left == 0 || group_retired);
    assign data_taken = slice_data_ready && slice_data_valid;
    // On framing error, the upstream framer discards the rest of this NAL itself.
    assign input_end = last_seen || (data_taken && (slice_data_last || slice_data_error));
    assign source_exhausted = !rst && phase == FEED && last_seen && !from_prefix && group_left == 0;
    assign bad_prefix = event_prefix_bytes > 5'd18 || event_cabac_start_byte > event_prefix_bytes;

    always_ff @(posedge clk) begin
        if (rst) begin
            phase <= IDLE;
            prefix <= '0;
            prefix_left <= '0;
            group_data <= '0;
            group_left <= '0;
            bit_index <= 3'd7;
            last_seen <= 1'b0;
            slice_error <= 1'b0;
            slice_complete <= 1'b0;
        end else begin
            slice_complete <= 1'b0;
            if (event_ready && event_valid) begin
                prefix <= event_prefix;
                prefix_left <= bad_prefix ? 5'd0 : event_prefix_bytes - event_cabac_start_byte;
                group_left <= '0;
                bit_index <= 3'd7;
                last_seen <= event_prefix_last;
                slice_error <= bad_prefix;
                phase <= bad_prefix ? DRAIN : START;
            end else if (phase != IDLE) begin
                last_seen <= input_end;
                if (source_exhausted && bit_ready) slice_error <= 1'b1;

                if (start_valid && start_ready) phase <= FEED;

                if (bit_taken) begin
                    bit_index <= bit_index - 3'd1;
                    if (bit_index == 0) begin
                        if (from_prefix) begin
                            prefix_left <= prefix_left - 5'd1;
                        end else begin
                            group_data <= {8'b0, group_data[23:8]};
                            group_left <= group_left - 2'd1;
                        end
                    end
                end

                if (data_taken) begin
                    if (slice_data_error || (slice_data_count == 0 && !slice_data_last)) slice_error <= 1'b1;
                    if (phase != DRAIN && !slice_data_error) begin
                        group_data <= slice_data;
                        group_left <= slice_data_count;
                    end
                end

                if (slice_finish || phase == DRAIN) begin
                    phase <= input_end ? IDLE : DRAIN;
                    slice_complete <= input_end;
                end
            end
        end
    end
endmodule
