// Virtual JTAG transport for the same static mailbox used by PCIe BAR0.
module hawkeye_jtag_mailbox #(parameter int INSTANCE_INDEX = 2) (
    input  logic        control_clk, reset_n,
    output logic        request_valid,
    input  logic        request_ready,
    output logic        request_write,
    output logic [7:0]  request_address,
    output logic [31:0] request_data,
    input  logic        response_valid,
    output logic        response_ready,
    input  logic        response_error,
    input  logic [31:0] response_data
);
    wire tck, tdi, tdo, capture_dr, shift_dr, update_dr;
    wire [1:0] ir;

    sld_virtual_jtag #(.sld_auto_instance_index("NO"), .sld_instance_index(INSTANCE_INDEX), .sld_ir_width(2)) jtag (
        .tck, .tdi, .tdo, .ir_in(ir), .ir_out(2'b0),
        .virtual_state_cdr(capture_dr), .virtual_state_sdr(shift_dr), .virtual_state_udr(update_dr)
    );

    hawkeye_jtag_mailbox_scan scan (
        .control_clk, .reset_n, .tck, .tdi, .tdo, .capture_dr, .shift_dr, .update_dr,
        .mailbox_selected(ir == 2'd1), .request_valid, .request_ready, .request_write,
        .request_address, .request_data, .response_valid, .response_ready, .response_error, .response_data
    );
endmodule

// A scan submits at Update-DR and takes a snapshot at Capture-DR. An ACK
// only consumes a reply present in that snapshot, even if a reply arrives
// while TCK is shifting the word. The host keeps one request outstanding.
module hawkeye_jtag_mailbox_scan (
    input  logic        control_clk, reset_n,
    input  logic        tck, tdi, capture_dr, shift_dr, update_dr, mailbox_selected,
    output logic        tdo,
    output logic        request_valid,
    input  logic        request_ready,
    output logic        request_write,
    output logic [7:0]  request_address,
    output logic [31:0] request_data,
    input  logic        response_valid,
    output logic        response_ready,
    input  logic        response_error,
    input  logic [31:0] response_data
);
    logic [63:0] scan_word;
    logic source_ready, source_reply, captured_reply, overrun;
    logic [32:0] reply;
    wire apply = update_dr && mailbox_selected;
    wire submit = apply && scan_word[63];
    wire acknowledge = apply && scan_word[62] && captured_reply;
    assign tdo = scan_word[0];

    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION \"FORCED IF ASYNCHRONOUS\"" *)
    logic [1:0] scan_reset_sync = '0;
    always_ff @(posedge tck or negedge reset_n) begin
        if (!reset_n) scan_reset_sync <= '0;
        else scan_reset_sync <= {scan_reset_sync[0], 1'b1};
    end

    always_ff @(posedge tck or negedge scan_reset_sync[1]) begin
        if (!scan_reset_sync[1]) begin
            scan_word <= '0;
            captured_reply <= 0;
            overrun <= 0;
        end else begin
            if (capture_dr) begin
                scan_word <= mailbox_selected ?
                    {source_reply ? reply[31:0] : 32'd0, 28'd0, overrun,
                     source_reply && reply[32], source_reply, source_ready} : 64'h00000000484a4d31; // HJM1
                captured_reply <= mailbox_selected && source_reply;
            end else if (shift_dr) begin
                scan_word <= {tdi, scan_word[63:1]};
            end
            if (submit && !source_ready) overrun <= 1;
            else if (apply && scan_word[61]) overrun <= 0;
        end
    end

    hawkeye_transaction_cdc request_bridge (
        .source_clk(tck), .target_clk(control_clk), .reset_n,
        .source_request_valid(submit), .source_request_ready(source_ready), .source_request(scan_word[40:0]),
        .source_response_valid(source_reply), .source_response_ready(acknowledge), .source_response(reply),
        .target_request_valid(request_valid), .target_request_ready(request_ready),
        .target_request({request_write, request_address, request_data}), .target_response_valid(response_valid),
        .target_response_ready(response_ready), .target_response({response_error, response_data})
    );
endmodule

// Responses retain their source until accepted. The bench uses one host
// at a time because the PCIe and JTAG transports share mailbox registers.
module hawkeye_mailbox_arbiter (
    input  logic              clk, reset_n,
    input  logic [1:0]        source_request_valid,
    output logic [1:0]        source_request_ready,
    input  logic [1:0][40:0] source_request,
    output logic [1:0]        source_response_valid,
    input  logic [1:0]        source_response_ready,
    output logic [1:0][32:0] source_response,
    output logic              request_valid,
    input  logic              request_ready,
    output logic [40:0]       request,
    input  logic              response_valid,
    output logic              response_ready,
    input  logic [32:0]       response
);
    typedef enum logic [1:0] {IDLE, REQUEST, RESPONSE} state_t;
    state_t state;
    logic owner;

    always_comb begin
        source_request_ready = '0;
        source_response_valid = '0;
        request_valid = 0;
        response_ready = 0;
        if (state == REQUEST) begin
            request_valid = source_request_valid[owner];
            source_request_ready[owner] = request_ready;
        end
        if (state == RESPONSE) begin
            source_response_valid[owner] = response_valid;
            response_ready = source_response_ready[owner];
        end
    end
    assign source_response = {response, response};
    assign request = source_request[owner];

    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            state <= IDLE;
            owner <= 0;
        end else begin
            case (state)
                IDLE: if (|source_request_valid) begin
                    owner <= source_request_valid[1];
                    state <= REQUEST;
                end
                REQUEST: if (request_valid && request_ready) state <= RESPONSE;
                RESPONSE: if (response_valid && response_ready) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
