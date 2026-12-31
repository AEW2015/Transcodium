// Keep this read-only JTAG transport alive even if the PCIe domain is in reset.
module hawkeye_boot_jtag (
    input logic clk, reset_n,
    input logic [31:0] status, detail
);
    wire request_valid, request_write, response_ready;
    wire [7:0] request_address;
    wire [31:0] request_data;
    wire read_request = !request_write && request_data == 0;
    logic response_valid, response_error;
    logic [31:0] response_data;

    hawkeye_jtag_mailbox #(.INSTANCE_INDEX(5)) port (
        .control_clk(clk), .reset_n, .request_valid, .request_ready(!response_valid),
        .request_write, .request_address, .request_data, .response_valid, .response_ready,
        .response_error, .response_data
    );

    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            response_valid <= 1'b0;
            response_error <= 1'b0;
            response_data <= '0;
        end else if (response_valid) begin
            if (response_ready) response_valid <= 1'b0;
        end else if (request_valid) begin
            response_valid <= 1'b1;
            response_error <= !read_request;
            response_data <= '0;
            if (read_request)
                case (request_address)
                    8'h6c: response_data <= 32'h48425331;
                    8'h6d: response_data <= status;
                    8'h6e: response_data <= detail;
                    default: response_error <= 1'b1;
                endcase
        end
    end
endmodule
