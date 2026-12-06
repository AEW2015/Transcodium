`timescale 1ns/1ps

// Two ordered 256-bit AXI clients. Each channel can have a single burst
// outstanding. Read and write arbitration are independent. Clock-domain
// crossings belong outside this module and all three ports share reset.
module axi_video_dual (
    input  logic clk, rst,
    input  logic [1:0] s_arvalid,
    output logic [1:0] s_arready,
    input  logic [1:0][63:0] s_araddr,
    input  logic [1:0][7:0] s_arlen,
    output logic [1:0] s_rvalid,
    input  logic [1:0] s_rready,
    output logic [255:0] s_rdata,
    output logic [1:0] s_rresp,
    output logic s_rlast,

    input  logic [1:0] s_awvalid,
    output logic [1:0] s_awready,
    input  logic [1:0][63:0] s_awaddr,
    input  logic [1:0][7:0] s_awlen,
    input  logic [1:0] s_wvalid,
    output logic [1:0] s_wready,
    input  logic [1:0][255:0] s_wdata,
    input  logic [1:0][31:0] s_wstrb,
    input  logic [1:0] s_wlast,
    output logic [1:0] s_bvalid,
    input  logic [1:0] s_bready,
    output logic [1:0] s_bresp,

    output logic arvalid,
    input  logic arready,
    output logic [63:0] araddr,
    output logic [7:0] arlen,
    output wire [2:0] arsize,
    output wire [1:0] arburst,
    input  logic rvalid,
    output logic rready,
    input  logic [255:0] rdata,
    input  logic [1:0] rresp,
    input  logic rlast,

    output logic awvalid,
    input  logic awready,
    output logic [63:0] awaddr,
    output logic [7:0] awlen,
    output wire [2:0] awsize,
    output wire [1:0] awburst,
    output logic wvalid,
    input  logic wready,
    output logic [255:0] wdata,
    output logic [31:0] wstrb,
    output logic wlast,
    input  logic bvalid,
    output logic bready,
    input  logic [1:0] bresp
);
    typedef enum logic [1:0] {R_IDLE, R_ADDRESS, R_DATA} read_state_t;
    typedef enum logic [1:0] {W_IDLE, W_ADDRESS, W_DATA, W_RESPONSE} write_state_t;
    read_state_t read_state;
    write_state_t write_state;
    logic read_owner, write_owner, read_next, write_next;
    wire read_choice = s_arvalid[1] && (!s_arvalid[0] || read_next);
    wire write_choice = s_awvalid[1] && (!s_awvalid[0] || write_next);

    // Both upstream users issue aligned 32-byte INCR transactions.
    assign arsize = 3'd5;
    assign awsize = 3'd5;
    assign arburst = 2'b01;
    assign awburst = 2'b01;
    assign s_rdata = rdata;
    assign s_rlast = rlast;
    assign s_rresp = rresp;
    assign s_bresp = bresp;

    // The held address registers preserve AW/AR while the memory stalls.
    // Each selected owner stays latched through the final R or B handshake.
    always_comb begin
        s_arready = '0;
        s_awready = '0;
        s_rvalid = '0;
        s_wready = '0;
        s_bvalid = '0;
        if (!rst && read_state == R_IDLE)
            s_arready[read_choice] = 1;
        if (!rst && write_state == W_IDLE)
            s_awready[write_choice] = 1;
        if (!rst && read_state == R_DATA)
            s_rvalid[read_owner] = rvalid;
        if (!rst && write_state == W_DATA)
            s_wready[write_owner] = wready;
        if (!rst && write_state == W_RESPONSE)
            s_bvalid[write_owner] = bvalid;
    end
    assign arvalid = !rst && read_state == R_ADDRESS;
    assign rready = !rst && read_state == R_DATA && s_rready[read_owner];
    assign awvalid = !rst && write_state == W_ADDRESS;
    assign wvalid = !rst && write_state == W_DATA && s_wvalid[write_owner];
    assign wdata = s_wdata[write_owner];
    assign wstrb = s_wstrb[write_owner];
    assign wlast = s_wlast[write_owner];
    assign bready = !rst && write_state == W_RESPONSE && s_bready[write_owner];

    always_ff @(posedge clk) begin
        if (rst) begin
            read_state <= R_IDLE;
            write_state <= W_IDLE;
            read_next <= 0;
            write_next <= 0;
            read_owner <= 0;
            write_owner <= 0;
        end else begin
            case (read_state)
                R_IDLE: if (|(s_arready & s_arvalid)) begin
                    araddr <= s_araddr[read_choice];
                    arlen <= s_arlen[read_choice];
                    read_owner <= read_choice;
                    read_next <= !read_choice;
                    read_state <= R_ADDRESS;
                end
                R_ADDRESS: if (arready) read_state <= R_DATA;
                R_DATA: if (rvalid && rready && rlast) read_state <= R_IDLE;
                default: read_state <= R_IDLE;
            endcase
            case (write_state)
                W_IDLE: if (|(s_awready & s_awvalid)) begin
                    awaddr <= s_awaddr[write_choice];
                    awlen <= s_awlen[write_choice];
                    write_owner <= write_choice;
                    write_next <= !write_choice;
                    write_state <= W_ADDRESS;
                end
                W_ADDRESS: if (awready) write_state <= W_DATA;
                W_DATA: if (wvalid && wready && wlast) write_state <= W_RESPONSE;
                W_RESPONSE: if (bvalid && bready) write_state <= W_IDLE;
                default: write_state <= W_IDLE;
            endcase
        end
    end
endmodule
