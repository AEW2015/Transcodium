// Serial PIO DDR access to a bank shared with a persona. A host request owns
// the AXI boundary until its final response. Codec traffic wins admission.
module hawkeye_host_emif_port #(
    parameter bit REGISTER_PIO_GRANT = 1'b0
) (
    input  logic clk,
    input  logic reset_n,
    input  logic bridge_idle,
    input  logic request_valid,
    output logic request_ready,
    input  logic request_write,
    input  logic [63:0] request_address,
    input  logic [31:0] request_data,
    output logic response_valid,
    input  logic response_ready,
    output logic response_error,
    output logic [31:0] response_data,

    input  hawkeye_mem_pkg::mem_request_t persona_request,
    output hawkeye_mem_pkg::mem_response_t persona_response,
    output hawkeye_mem_pkg::mem_request_t bridge_request,
    input  hawkeye_mem_pkg::mem_response_t bridge_response
);
    import hawkeye_mem_pkg::*;
    typedef enum logic [2:0] {IDLE, WRITE, WAIT_B, READ, WAIT_R, REPLY, LAUNCH} state_t;
    state_t state;
    logic aw_sent, w_sent, offered_write;
    logic [63:0] address;
    logic [31:0] value;
    wire [2:0] lane = address[4:2];
    wire [63:0] aligned_address = {address[63:5], 5'd0};
    wire [255:0] aligned_reply = bridge_response.rdata >> {lane, 5'b00000};
    localparam logic [6:0] HOST_ID = 7'h7f;

    assign request_ready = state == IDLE && bridge_idle &&
                           !persona_request.awvalid && !persona_request.wvalid && !persona_request.arvalid;
    // A true grant checks live DDR drain and current persona offers. LAUNCH
    // owns the port and dispatches from a registered tuple on the next edge.
    wire grant = state == IDLE && request_valid && request_ready;
    wire capture_offer = REGISTER_PIO_GRANT ? state == IDLE && request_valid : grant;
    wire launch_pio = REGISTER_PIO_GRANT ? state == LAUNCH : grant;
    wire launch_write = REGISTER_PIO_GRANT ? offered_write : request_write;
    wire launch_bad = (REGISTER_PIO_GRANT ? address[1:0] : request_address[1:0]) != 0;

    assign response_valid = state == REPLY;
    assign persona_response = state == IDLE ? bridge_response : '0;

    always_comb begin
        bridge_request = '0;
        case (state)
            IDLE: bridge_request = persona_request;
            WRITE: begin
                bridge_request.awvalid = !aw_sent;
                bridge_request.awaddr = aligned_address;
                bridge_request.awid = HOST_ID;
                bridge_request.wvalid = !w_sent;
                bridge_request.wdata = 256'(value) << {lane, 5'b00000};
                bridge_request.wstrb = 32'h0000000f << {lane, 2'b00};
            end
            WAIT_B: bridge_request.bready = 1;
            READ: begin
                bridge_request.arvalid = 1;
                bridge_request.araddr = aligned_address;
                bridge_request.arid = HOST_ID;
            end
            WAIT_R: bridge_request.rready = 1;
            default: begin end
        endcase
    end

    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            state <= IDLE;
            address <= 0;
            value <= 0;
            offered_write <= 0;
            aw_sent <= 0;
            w_sent <= 0;
            response_data <= 0;
            response_error <= 0;
        end else begin
            if (capture_offer) begin
                address <= request_address;
                value <= request_data;
                offered_write <= request_write;
            end
            if (launch_pio) begin
                aw_sent <= 0;
                w_sent <= 0;
                response_data <= 0;
                response_error <= launch_bad;
                if (launch_bad)
                    state <= REPLY;
                else
                    state <= launch_write ? WRITE : READ;
            end else case (state)
                IDLE: if (REGISTER_PIO_GRANT && grant) state <= LAUNCH;
                WRITE: begin
                    aw_sent <= aw_sent || bridge_response.awready;
                    w_sent <= w_sent || bridge_response.wready;
                    if ((aw_sent || bridge_response.awready) && (w_sent || bridge_response.wready))
                        state <= WAIT_B;
                end
                WAIT_B: if (bridge_response.bvalid) begin
                    response_error <= bridge_response.bid != HOST_ID || bridge_response.bresp != 0;
                    state <= REPLY;
                end
                READ: if (bridge_response.arready) state <= WAIT_R;
                WAIT_R: if (bridge_response.rvalid) begin
                    response_error <= bridge_response.rid != HOST_ID || bridge_response.rresp != 0 || !bridge_response.rlast;
                    response_data <= aligned_reply[31:0];
                    state <= REPLY;
                end
                REPLY: if (response_ready) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
