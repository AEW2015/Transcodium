// Shadow-load and publish both explicit Sony PPS weight sets. A picture keeps
// its active weights until its decoder clears picture_busy.
module avc_sony_weight_store (
    input  logic        clk, reset, picture_busy,
    input  logic        load_valid,
    output logic        load_ready,
    input  logic [7:0]  load_pps,
    input  logic        weight_valid,
    output logic        weight_ready,
    input  logic [2:0]  weight_list,
    input  logic [5:0]  weight_raster_index,
    input  logic [7:0]  weight_value,
    input  logic        finish_valid,
    output logic        finish_ready,
    input  logic        parser_error,
    output logic        load_result_valid,
    input  logic        load_result_ready,
    output logic        load_error,
    input  logic        read_valid,
    output logic        read_ready,
    input  logic [7:0]  read_pps,
    input  logic [2:0]  read_list,
    input  logic [5:0]  read_raster_index,
    output logic        result_valid,
    input  logic        result_ready,
    output logic        read_error,
    output logic [7:0]  result_weight
);
    localparam int WEIGHTS = 224;
    logic [7:0] weights [4][WEIGHTS];
    logic [1:0] active_bank, available;
    logic [WEIGHTS-1:0] received;
    logic loading, loading_pps, loading_bank, bad_weight;

    function automatic logic [7:0] address(input logic [2:0] list, input logic [5:0] index);
        if (list < 6) return {1'b0, list, 4'b0} + 8'(index);
        return (list == 6 ? 8'd96 : 8'd160) + 8'(index);
    endfunction

    function automatic logic valid_location(input logic [2:0] list, input logic [5:0] index);
        return list >= 6 || index < 16;
    endfunction

    wire [7:0] write_address = address(weight_list, weight_raster_index);
    wire [7:0] read_address = address(read_list, read_raster_index);
    wire valid_load_pps = load_pps[7:1] == 7'd1;
    wire valid_read_pps = read_pps[7:1] == 7'd1;
    wire invalid_write = !valid_location(weight_list, weight_raster_index) || weight_value == 0;
    wire invalid_read = !valid_read_pps || !available[read_pps[0]] || !valid_location(read_list, read_raster_index);

    assign load_ready = !reset && !loading && !load_result_valid;
    assign weight_ready = !reset && loading;
    assign finish_ready = !reset && loading && !picture_busy && !weight_valid;
    assign read_ready = !reset && (!result_valid || result_ready);

    always_ff @(posedge clk) begin
        if (reset) begin
            active_bank <= 0;
            available <= 0;
            loading <= 0;
            load_result_valid <= 0;
            result_valid <= 0;
        end else begin
            if (load_result_valid && load_result_ready)
                load_result_valid <= 0;
            if (load_valid && load_ready) begin
                if (valid_load_pps) begin
                    loading <= 1;
                    loading_pps <= load_pps[0];
                    loading_bank <= !active_bank[load_pps[0]];
                    received <= '0;
                    bad_weight <= 0;
                end else begin
                    load_result_valid <= 1;
                    load_error <= 1;
                end
            end
            if (weight_valid && weight_ready) begin
                if (invalid_write || received[write_address])
                    bad_weight <= 1;
                else begin
                    received[write_address] <= 1;
                    weights[{loading_pps, loading_bank}][write_address] <= weight_value;
                end
            end
            if (finish_valid && finish_ready) begin
                load_result_valid <= 1;
                load_error <= parser_error || bad_weight || !(&received);
                loading <= 0;
                if (!parser_error && !bad_weight && (&received)) begin
                    active_bank[loading_pps] <= loading_bank;
                    available[loading_pps] <= 1;
                end
            end
            if (read_ready) begin
                result_valid <= read_valid;
                if (read_valid) begin
                    read_error <= invalid_read;
                    result_weight <= invalid_read ? 0 : weights[{read_pps[0], active_bank[read_pps[0]]}][read_address];
                end
            end
        end
    end
endmodule
