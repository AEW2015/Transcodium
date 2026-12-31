// The test master owns the physical bank until it has completed and the
// supervisor releases both ports. The codec sees backpressure until handoff.
module hawkeye_boot_ddr_port #(
    parameter int DATA_WIDTH = 256, ADDR_WIDTH = 25
) (
    input logic clk, reset_n, calibrated, boot_test_own,
    input logic normal_read, normal_write,
    input logic [ADDR_WIDTH-1:0] normal_address,
    input logic [DATA_WIDTH-1:0] normal_data,
    input logic [DATA_WIDTH/8-1:0] normal_enable,
    input logic [6:0] normal_burst,
    output wire read, write,
    output wire [ADDR_WIDTH-1:0] address,
    output wire [DATA_WIDTH-1:0] data,
    output wire [DATA_WIDTH/8-1:0] enable,
    output wire [6:0] burst,
    input logic ready, read_valid,
    input logic [DATA_WIDTH-1:0] read_data,
    output wire normal_ready, normal_read_valid, pass, fault
);
    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION \"FORCED IF ASYNCHRONOUS\"" *)
    logic [1:0] own_sync = '1;
    wire test_own = own_sync[1];
    wire test_read, test_write, fail, timeout;
    wire [ADDR_WIDTH-1:0] test_address;
    wire [DATA_WIDTH-1:0] test_data;
    always_ff @(posedge clk or negedge reset_n)
        if (!reset_n) own_sync <= '1;
        else own_sync <= {own_sync[0], boot_test_own};

    assign read = test_own ? test_read : normal_read;
    assign write = test_own ? test_write : normal_write;
    assign address = test_own ? test_address : normal_address;
    assign data = test_own ? test_data : normal_data;
    assign enable = test_own ? '1 : normal_enable;
    assign burst = test_own ? 7'd1 : normal_burst;
    assign normal_ready = !test_own && ready;
    assign normal_read_valid = !test_own && read_valid;
    assign fault = fail || timeout;

    // Use a small region at startup, before the codec can own any DDR address.
    native_memory_test #(.DATA_WIDTH(DATA_WIDTH), .ADDR_WIDTH(ADDR_WIDTH),
                         .SPARSE_REGIONS(1'b0), .REGION_BYTES_LOG2(12)) test_bank (
        .clk, .reset_n, .calibrated(calibrated && test_own),
        .amm_ready(ready && test_own), .amm_readdatavalid(read_valid && test_own), .amm_readdata(read_data),
        .amm_read(test_read), .amm_write(test_write), .amm_address(test_address), .amm_writedata(test_data),
        .pass, .fail, .timeout, .verified_regions_gray(), .failure_address(), .failure_words()
    );
endmodule
