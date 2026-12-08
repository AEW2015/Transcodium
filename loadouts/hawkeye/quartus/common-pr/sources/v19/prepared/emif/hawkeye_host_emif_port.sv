// Serial PIO DDR access to a bank shared with a persona. A host request owns
// the AXI boundary until its final response. Codec traffic wins admission.
module hawkeye_host_emif_port (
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
    typedef enum logic [2:0] {IDLE, WRITE, WAIT_B, READ, WAIT_R, REPLY} state_t;
    state_t state;
    logic aw_sent, w_sent;
    logic [63:0] address;
    logic [31:0] value;
    logic [31:0] reply_read_data;
    logic reply_has_read_data;
    wire [2:0] lane = address[4:2];
    wire [63:0] aligned_address = {address[63:5], 5'd0};
    wire [255:0] aligned_reply = bridge_response.rdata >> {lane, 5'b00000};
    localparam logic [6:0] HOST_ID = 7'h7f;

    assign request_ready = state == IDLE && bridge_idle &&
                           !persona_request.awvalid && !persona_request.wvalid && !persona_request.arvalid;
    assign response_valid = state == REPLY;
    assign response_data = reply_has_read_data ? reply_read_data : 32'd0;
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

    // A returned read word only changes in WAIT_R. Bridge-idle and
    // persona-request arbitration cannot reach this payload's enable.
    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n)
            reply_read_data <= 0;
        else if (state == WAIT_R && bridge_response.rvalid)
            reply_read_data <= aligned_reply[31:0];
    end

    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            state <= IDLE;
            address <= 0;
            value <= 0;
            aw_sent <= 0;
            w_sent <= 0;
            reply_has_read_data <= 0;
            response_error <= 0;
        end else begin
            case (state)
                IDLE: if (request_valid && request_ready) begin
                    address <= request_address;
                    value <= request_data;
                    aw_sent <= 0;
                    w_sent <= 0;
                    reply_has_read_data <= 0;
                    response_error <= request_address[1:0] != 0;
                    if (request_address[1:0] != 0)
                        state <= REPLY;
                    else
                        state <= request_write ? WRITE : READ;
                end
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
                    reply_has_read_data <= 1;
                    state <= REPLY;
                end
                REPLY: if (response_ready) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
