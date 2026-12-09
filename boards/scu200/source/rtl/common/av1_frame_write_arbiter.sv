`timescale 1ns/1ps

// One AXI ID serves the source and reconstruction writers. Keep AW and W
// on the same writer until both finish, then retain its tag through B.
// A codec soft reset is handled by the writers as they drain accepted work.
module av1_frame_write_arbiter (
    input logic clk, reset,
    input logic [1:0] awvalid,
    output logic [1:0] awready,
    input logic [1:0][63:0] awaddr,
    input logic [1:0][7:0] awlen,
    input logic [1:0] wvalid,
    output logic [1:0] wready,
    input logic [1:0][255:0] wdata,
    input logic [1:0][31:0] wstrb,
    input logic [1:0] wlast,
    output logic [1:0] bvalid,
    input logic [1:0] bready,
    output logic [1:0][1:0] bresp,

    output logic m_axi_awvalid,
    input logic m_axi_awready,
    output logic [63:0] m_axi_awaddr,
    output logic [7:0] m_axi_awlen,
    output logic m_axi_wvalid,
    input logic m_axi_wready,
    output logic [255:0] m_axi_wdata,
    output logic [31:0] m_axi_wstrb,
    output logic m_axi_wlast,
    input logic m_axi_bvalid,
    output logic m_axi_bready,
    input logic [1:0] m_axi_bresp,
    output logic idle
);
    logic burst_owned, owner, next_lane, address_sent, data_sent;
    logic [3:0] response_owner;
    logic [1:0] response_head, response_tail;
    logic [2:0] response_count;

    wire [1:0] request = awvalid | wvalid;
    wire use_lane = burst_owned ? owner : (request[next_lane] ? next_lane : !next_lane);
    wire route_burst = !reset && (burst_owned || (response_count != 4 && (|request)));
    wire route_address = route_burst && !(burst_owned && address_sent);
    wire route_data = route_burst && !(burst_owned && data_sent);
    assign m_axi_awvalid = route_address && awvalid[use_lane];
    assign m_axi_awaddr = awaddr[use_lane];
    assign m_axi_awlen = awlen[use_lane];
    assign m_axi_wvalid = route_data && wvalid[use_lane];
    assign m_axi_wdata = wdata[use_lane];
    assign m_axi_wstrb = wstrb[use_lane];
    assign m_axi_wlast = wlast[use_lane];

    for (genvar lane = 0; lane < 2; lane++) begin : clients
        assign awready[lane] = route_address && use_lane == 1'(lane) && m_axi_awready;
        assign wready[lane] = route_data && use_lane == 1'(lane) && m_axi_wready;
        assign bvalid[lane] = !reset && response_count != 0 &&
                              response_owner[response_head] == 1'(lane) && m_axi_bvalid;
        assign bresp[lane] = m_axi_bresp;
    end

    assign m_axi_bready = !reset && response_count != 0 && bready[response_owner[response_head]];
    assign idle = !reset && !burst_owned && response_count == 0 && !(|request);
    wire send_address = m_axi_awvalid && m_axi_awready;
    wire send_last = m_axi_wvalid && m_axi_wready && m_axi_wlast;
    wire retire_response = m_axi_bvalid && m_axi_bready;
    wire finish_burst = route_burst && ((burst_owned && address_sent) || send_address) &&
                                     ((burst_owned && data_sent) || send_last);

    always_ff @(posedge clk) begin
        if (reset) begin
            burst_owned <= 0;
            next_lane <= 0;
            address_sent <= 0;
            data_sent <= 0;
            response_head <= 0;
            response_tail <= 0;
            response_count <= 0;
        end else begin
            // Claim the burst even when DDR stalls both channels. A later
            // request from the other writer must not change the offered beat.
            if (route_burst) begin
                owner <= use_lane;
                burst_owned <= !finish_burst;
                address_sent <= !finish_burst && ((burst_owned && address_sent) || send_address);
                data_sent <= !finish_burst && ((burst_owned && data_sent) || send_last);
            end
            if (finish_burst) begin
                next_lane <= !use_lane;
                response_owner[response_tail] <= use_lane;
                response_tail <= response_tail + 1'b1;
            end
            if (retire_response) response_head <= response_head + 1'b1;
            case ({finish_burst, retire_response})
                2'b10: response_count <= response_count + 1'b1;
                2'b01: response_count <= response_count - 1'b1;
                default: ;
            endcase
        end
    end
endmodule
