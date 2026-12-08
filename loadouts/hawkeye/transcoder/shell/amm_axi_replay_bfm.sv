// Present native 256-bit AMM commands to the existing AXI memory oracle.
// This is a replay transactor, clocked with the modeled 200 MHz EMIF port.
module amm_axi_replay_bfm #(
    parameter logic [63:0] BASE = 64'h0200_0000,
    parameter bit POSTED_WRITES = 0
) (
    input logic clk,
    input logic reset_n,
    input logic amm_read,
    input logic amm_write,
    input logic [24:0] amm_address,
    input logic [255:0] amm_writedata,
    input logic [31:0] amm_byteenable,
    input logic [6:0] amm_burstcount,
    output logic amm_ready,
    output logic amm_readdatavalid,
    output logic [255:0] amm_readdata,

    output logic awvalid,
    input logic awready,
    output logic [63:0] awaddr,
    output logic [6:0] awid,
    output logic wvalid,
    input logic wready,
    output logic [255:0] wdata,
    output logic [31:0] wstrb,
    input logic bvalid,
    output logic bready,
    input logic [6:0] bid,
    output logic arvalid,
    input logic arready,
    output logic [63:0] araddr,
    output logic [7:0] arlen,
    output logic [6:0] arid,
    input logic rvalid,
    output logic rready,
    input logic rlast,
    input logic [6:0] rid,
    input logic [255:0] rdata
);
    typedef enum logic [1:0] {IDLE, WRITE, WAIT_B} write_state_t;
    write_state_t state;
    logic [63:0] write_address, read_address;
    logic [7:0] read_length;
    logic addr_sent, data_sent;
    logic read_pending;
    logic [5:0] read_credit;
    wire read_accepted = arvalid && arready;
    wire read_returned = rvalid && rready;
    wire [63:0] native_address = BASE + {34'd0, amm_address, 5'd0};

    assign amm_ready = reset_n && state == IDLE &&
                       (amm_write ? !read_pending && read_credit == 0 : !read_pending || arready);
    assign awvalid = state == WRITE && !addr_sent;
    assign wvalid = state == WRITE && !data_sent;
    assign bready = reset_n && (POSTED_WRITES || state == WAIT_B);
    assign awaddr = write_address;
    assign araddr = read_address;
    assign awid = 0;
    assign arid = 0;
    assign arlen = read_length;
    assign arvalid = read_pending;
    assign rready = read_credit != 0;
    assign amm_readdatavalid = read_returned;
    assign amm_readdata = rdata;

    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            state <= IDLE;
            addr_sent <= 0;
            data_sent <= 0;
            write_address <= 0;
            read_address <= 0;
            read_length <= 0;
            read_pending <= 0;
            read_credit <= 0;
            wdata <= 0;
            wstrb <= 0;
        end else begin
            if (amm_read && amm_ready) begin
                read_address <= native_address;
                read_length <= {1'b0, amm_burstcount} - 8'd1;
                read_pending <= 1;
            end else if (read_accepted) begin
                read_pending <= 0;
            end
            case ({read_accepted, read_returned && rlast})
                2'b10: read_credit <= read_credit + 1'b1;
                2'b01: read_credit <= read_credit - 1'b1;
                default: begin end
            endcase
            if (read_returned && rid != 0)
                $fatal(1, "invalid emulated AMM read response");
            if (bvalid && bready && bid != 0)
                $fatal(1, "invalid emulated AMM write response");
            case (state)
                IDLE: if (amm_write && amm_ready) begin
                    write_address <= native_address;
                    wdata <= amm_writedata;
                    wstrb <= amm_byteenable;
                    addr_sent <= 0;
                    data_sent <= 0;
                    state <= WRITE;
                end
                WRITE: begin
                    addr_sent <= addr_sent || awready;
                    data_sent <= data_sent || wready;
                    // The oracle applies the write when both channels arrive. Its
                    // optional AXI response delay need not pace native commands.
                    if ((addr_sent || awready) && (data_sent || wready))
                        state <= POSTED_WRITES ? IDLE : WAIT_B;
                end
                WAIT_B: if (bvalid) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
