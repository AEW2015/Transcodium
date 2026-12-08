// Cross one exclusive codec slot reservation between PCIe and the static
// mailbox. A grant racing a source-side timeout gets explicitly returned.
module hawkeye_dma_ownership (
    input logic core_clk, control_clk, reset_n, legacy_idle,
    input logic h2c_reserve, h2c_bank, h2c_slot, h2c_release,
    output logic h2c_granted, h2c_released,
    input logic c2h_reserve, c2h_bank, c2h_release,
    input hawkeye_frame_pkg::frame_tag_t c2h_tag,
    output logic c2h_granted, c2h_released,
    output logic [31:0] c2h_length,
    input logic control_idle, control_request_valid, isolated,
    input logic [1:0] upload_available, lease_valid,
    input logic [1:0][31:0] lease_length,
    input logic [1:0][$bits(hawkeye_frame_pkg::frame_tag_t)-1:0] lease_tag,
    output logic [1:0] bulk_block
);
    import hawkeye_frame_pkg::*;
    localparam int REQUEST_BITS = 4 + $bits(frame_tag_t);
    typedef enum logic [2:0] {IDLE, WAIT_ACQUIRE, HELD, CANCEL, WAIT_RELEASE} core_state_t;
    core_state_t state;
    logic selected_c2h, selected_bank, selected_slot;
    frame_tag_t selected_tag;
    logic source_ready, source_response_valid;
    logic [32:0] source_response;
    logic target_valid, target_response_ready, target_response_valid;
    logic [REQUEST_BITS-1:0] target_request;
    logic [32:0] target_response;
    logic lock_held, lock_bank;

    wire acquisition = state == IDLE && legacy_idle && (h2c_reserve || c2h_reserve);
    wire selected_reserve = selected_c2h ? (c2h_reserve && c2h_bank == selected_bank && c2h_tag == selected_tag) :
                                          (h2c_reserve && h2c_bank == selected_bank && h2c_slot == selected_slot);
    wire selected_release = selected_c2h ? c2h_release : h2c_release;
    wire release_request = state == CANCEL || (state == HELD && selected_release);
    wire new_c2h = c2h_reserve && !h2c_reserve;
    wire new_bank = new_c2h ? c2h_bank : h2c_bank;
    wire [REQUEST_BITS-1:0] outgoing = acquisition ?
        {1'b0, new_c2h, new_bank, new_c2h ? 1'b0 : h2c_slot, c2h_tag} :
        {1'b1, selected_c2h, selected_bank, 1'b0, frame_tag_t'('0)};
    wire target_release, target_c2h, target_bank, target_slot;
    assign {target_release, target_c2h, target_bank, target_slot} = target_request[REQUEST_BITS-1 -: 4];
    wire frame_tag_t target_tag = target_request[$bits(frame_tag_t)-1:0];
    wire grant = !lock_held && !target_slot && control_idle && !control_request_valid && !isolated &&
                 (target_c2h ? (lease_valid[target_bank] && lease_tag[target_bank] == target_tag) :
                               (upload_available[target_bank] && !lease_valid[target_bank]));
    wire acquisition_done = state == WAIT_ACQUIRE && source_response_valid && source_response[32];
    wire release_done = state == WAIT_RELEASE && source_response_valid && source_response[32];
    assign h2c_granted = acquisition_done && !selected_c2h && selected_reserve;
    assign c2h_granted = acquisition_done && selected_c2h && selected_reserve;
    assign h2c_released = release_done && !selected_c2h && h2c_release;
    assign c2h_released = release_done && selected_c2h && c2h_release;
    assign c2h_length = source_response[31:0];
    assign bulk_block = lock_held ? (lock_bank ? 2'b10 : 2'b01) : 2'b00;

    hawkeye_transaction_cdc #(.REQUEST_WIDTH(REQUEST_BITS), .RESPONSE_WIDTH(33)) ownership_cdc (
        .source_clk(core_clk), .target_clk(control_clk), .reset_n,
        .source_request_valid(acquisition || release_request), .source_request_ready(source_ready),
        .source_request(outgoing), .source_response_valid(source_response_valid),
        .source_response_ready(1'b1), .source_response(source_response),
        .target_request_valid(target_valid), .target_request_ready(!target_response_valid),
        .target_request(target_request), .target_response_valid(target_response_valid),
        .target_response_ready(target_response_ready), .target_response(target_response)
    );

    always_ff @(posedge core_clk or negedge reset_n) begin
        if (!reset_n) begin
            state <= IDLE;
            selected_c2h <= 0;
            selected_bank <= 0;
            selected_slot <= 0;
            selected_tag <= '0;
        end else begin
            case (state)
                IDLE: if (acquisition && source_ready) begin
                    selected_c2h <= new_c2h;
                    selected_bank <= new_bank;
                    selected_slot <= h2c_slot;
                    selected_tag <= c2h_tag;
                    state <= WAIT_ACQUIRE;
                end
                WAIT_ACQUIRE: if (source_response_valid) begin
                    if (!source_response[32]) state <= IDLE;
                    else state <= selected_reserve ? HELD : CANCEL;
                end
                HELD, CANCEL: if (release_request && source_ready) state <= WAIT_RELEASE;
                WAIT_RELEASE: if (release_done) state <= IDLE;
                default: state <= CANCEL;
            endcase
        end
    end

    always_ff @(posedge control_clk or negedge reset_n) begin
        if (!reset_n) begin
            lock_held <= 0;
            lock_bank <= 0;
            target_response_valid <= 0;
            target_response <= 0;
        end else begin
            if (target_response_valid && target_response_ready)
                target_response_valid <= 0;
            if (target_valid && !target_response_valid) begin
                target_response_valid <= 1;
                target_response <= 0;
                if (target_release && lock_held && target_bank == lock_bank) begin
                    lock_held <= 0;
                    target_response[32] <= 1;
                end else if (!target_release && grant) begin
                    lock_held <= 1;
                    lock_bank <= target_bank;
                    target_response <= {1'b1, target_c2h ? lease_length[target_bank] : 32'd0};
                end
            end
        end
    end
endmodule
