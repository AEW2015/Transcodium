// Allow one outstanding native line per tile under a single ordered AXI read ID.
module av1_camera_line_issue #(
    parameter logic [6:0] READ_ID = 7'd2
) (
    input  logic clk, rst,
    input  logic [1:0] miss_valid,
    input  logic [27:0] miss_line[2],
    output logic idle,
    output logic response_valid, response_port, response_error,
    output logic arvalid,
    input  logic arready,
    output logic [32:0] araddr,
    output logic [7:0] arlen,
    output logic [6:0] arid,
    input  logic rvalid,
    output logic rready,
    input  logic [6:0] rid,
    input  logic [1:0] rresp,
    input  logic rlast
);
    logic [1:0] in_flight, eligible, outstanding;
    logic order[2], head, tail;
    logic offer, offer_port, choose_port, prefer_second;
    logic [27:0] offer_line;
    logic ar_fire, r_fire, draining;

    assign eligible = miss_valid & ~in_flight;
    assign choose_port = eligible[1] && (!eligible[0] || prefer_second);
    assign idle = !rst && !offer && outstanding == 0;
    assign arvalid = !rst && offer;
    assign araddr = {offer_line, 5'b0};
    assign arlen = 0;
    assign arid = READ_ID;
    assign ar_fire = arvalid && arready;
    assign rready = !rst && outstanding != 0;
    assign r_fire = rvalid && rready;
    assign response_valid = r_fire && rlast;
    assign response_port = order[head];
    assign response_error = draining || rid != READ_ID || rresp != 0;

    always_ff @(posedge clk) begin
        if (rst) begin
            offer <= 0;
            prefer_second <= 0;
            in_flight <= 0;
            head <= 0;
            tail <= 0;
            outstanding <= 0;
            draining <= 0;
        end else begin
            if (!offer && (|eligible) && !draining) begin
                offer <= 1;
                offer_port <= choose_port;
                offer_line <= miss_line[choose_port];
            end
            if (ar_fire) begin
                offer <= 0;
                prefer_second <= !offer_port;
                order[tail] <= offer_port;
                tail <= !tail;
                in_flight[offer_port] <= 1;
            end
            if (r_fire) draining <= !rlast;
            if (response_valid) begin
                head <= !head;
                in_flight[response_port] <= 0;
            end
            case ({ar_fire, response_valid})
                2'b10: outstanding <= outstanding + 1'b1;
                2'b01: outstanding <= outstanding - 1'b1;
                default: ;
            endcase
        end
    end
endmodule
