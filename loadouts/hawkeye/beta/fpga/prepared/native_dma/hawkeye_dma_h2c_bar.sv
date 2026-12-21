// QWORD-spaced, single-DWORD BAR0 ABI. Existing native diagnostic and PIO
// mailbox controls live in separate ranges.
module hawkeye_dma_h2c_bar #(
    parameter int RESERVE_TIMEOUT = 250000
) (
    input logic clk, reset_n,
    input logic [11:0] bar_address,
    input logic bar_write,
    input logic [31:0] bar_writedata,
    output logic [31:0] bar_readdata,
    output logic bar_selected, dma_busy,
    output logic reserve_valid, reserve_bank, reserve_slot,
    input logic reserve_ready,
    output logic release_valid, release_ok,
    input logic release_ready,
    output logic [31:0] release_length,
    output logic cmd_valid, slot_granted, cmd_bank, cmd_slot,
    input logic cmd_ready,
    output logic [63:0] cmd_host_base,
    output logic [31:0] cmd_host_span, cmd_length,
    input logic done_valid, quarantine,
    output logic done_ready,
    input logic [2:0] status
);
    localparam logic [11:0] ID = 12'h400, CAPS = 12'h408, HOST_LO = 12'h410,
        HOST_HI = 12'h418, SPAN = 12'h420, LENGTH = 12'h428, TARGET = 12'h430,
        GO = 12'h438, STATUS = 12'h440, COMPLETED_BYTES = 12'h448, ACK = 12'h450,
        MAX_LENGTH = 12'h458;
    localparam logic [2:0] BAD_TARGET = 6, NO_SLOT = 7;
    localparam int CLOCK_BITS = $clog2(RESERVE_TIMEOUT + 1);
    typedef enum logic [2:0] {IDLE, RESERVE, SUBMIT, ACTIVE, RELEASE, COMPLETE, LOCKED} state_t;
    state_t state;
    logic [CLOCK_BITS-1:0] reserve_ticks;
    logic [31:0] target;
    logic [2:0] final_status;

    localparam int WRITE_HOST_LO = 0, WRITE_HOST_HI = 1, WRITE_SPAN = 2,
                   WRITE_LENGTH = 3, WRITE_TARGET = 4;
    (* preserve, dont_retime *) logic [4:0] descriptor_write;
    (* preserve, dont_retime *) logic [31:0] descriptor_data;
    (* preserve, dont_retime *) logic clear_host_descriptor;
    logic [63:0] stored_host_base;
    logic [31:0] stored_host_span, stored_length, stored_target;
    wire host_ack = bar_write && bar_address == ACK && bar_writedata == 1;

    // The posted write and its data are visible immediately through forwarding.
    // The backing words only use local registered write and ACK selectors.
    assign cmd_host_base[31:0] = descriptor_write[WRITE_HOST_LO] ? descriptor_data :
                                 (clear_host_descriptor ? 32'd0 : stored_host_base[31:0]);
    assign cmd_host_base[63:32] = descriptor_write[WRITE_HOST_HI] ? descriptor_data :
                                  (clear_host_descriptor ? 32'd0 : stored_host_base[63:32]);
    assign cmd_host_span = descriptor_write[WRITE_SPAN] ? descriptor_data :
                           (clear_host_descriptor ? 32'd0 : stored_host_span);
    assign cmd_length = descriptor_write[WRITE_LENGTH] ? descriptor_data : stored_length;
    assign target = descriptor_write[WRITE_TARGET] ? descriptor_data : stored_target;

    always_ff @(posedge clk) descriptor_data <= bar_writedata;

    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            descriptor_write <= 0;
            clear_host_descriptor <= 0;
            stored_host_base <= 0;
            stored_host_span <= 0;
            stored_length <= 0;
            stored_target <= 0;
        end else begin
            descriptor_write <= 0;
            if (state == IDLE && bar_write) begin
                descriptor_write[WRITE_HOST_LO] <= bar_address == HOST_LO;
                descriptor_write[WRITE_HOST_HI] <= bar_address == HOST_HI;
                descriptor_write[WRITE_SPAN] <= bar_address == SPAN;
                descriptor_write[WRITE_LENGTH] <= bar_address == LENGTH;
                descriptor_write[WRITE_TARGET] <= bar_address == TARGET;
            end
            clear_host_descriptor <= state == COMPLETE && host_ack;
            if (clear_host_descriptor) begin
                stored_host_base <= 0;
                stored_host_span <= 0;
            end else begin
                if (descriptor_write[WRITE_HOST_LO]) stored_host_base[31:0] <= descriptor_data;
                if (descriptor_write[WRITE_HOST_HI]) stored_host_base[63:32] <= descriptor_data;
                if (descriptor_write[WRITE_SPAN]) stored_host_span <= descriptor_data;
            end
            if (descriptor_write[WRITE_LENGTH]) stored_length <= descriptor_data;
            if (descriptor_write[WRITE_TARGET]) stored_target <= descriptor_data;
        end
    end

    assign bar_selected = bar_address >= ID && bar_address < 12'h480;
    assign dma_busy = state != IDLE && state != COMPLETE;
    assign reserve_valid = state == RESERVE;
    assign reserve_bank = target[0];
    assign reserve_slot = target[1];
    assign cmd_bank = target[0];
    assign cmd_slot = target[1];
    assign cmd_valid = state == SUBMIT;
    assign slot_granted = state == SUBMIT;
    assign done_ready = state == ACTIVE;
    assign release_valid = state == RELEASE;
    assign release_ok = final_status == 0;
    assign release_length = cmd_length;

    always_comb begin
        bar_readdata = 0;
        case (bar_address)
            ID: bar_readdata = 32'h48444331;
            CAPS: bar_readdata = 32'd1;
            HOST_LO: bar_readdata = cmd_host_base[31:0];
            HOST_HI: bar_readdata = cmd_host_base[63:32];
            SPAN: bar_readdata = cmd_host_span;
            LENGTH: bar_readdata = cmd_length;
            TARGET: bar_readdata = target;
            STATUS: bar_readdata = {21'd0, final_status, 4'd0, state == LOCKED,
                                    (state == COMPLETE || state == LOCKED) && final_status != 0,
                                    state == COMPLETE || state == LOCKED, dma_busy};
            COMPLETED_BYTES: if (state == COMPLETE && final_status == 0)
                bar_readdata = cmd_length;
            MAX_LENGTH: bar_readdata = 32'h003fff80;
            default: begin end
        endcase
    end

    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            state <= IDLE;
            reserve_ticks <= 0;
            final_status <= 0;
        end else begin
            case (state)
                IDLE: if (bar_write) begin
                    case (bar_address)
                        GO: if (bar_writedata == 1) begin
                            final_status <= target[31:2] == 0 ? 3'd0 : BAD_TARGET;
                            reserve_ticks <= 0;
                            state <= target[31:2] == 0 ? RESERVE : COMPLETE;
                        end
                        default: begin end
                    endcase
                end
                RESERVE: if (reserve_ready) state <= SUBMIT;
                else if (reserve_ticks == CLOCK_BITS'(RESERVE_TIMEOUT)) begin
                    final_status <= NO_SLOT;
                    state <= COMPLETE;
                end else reserve_ticks <= reserve_ticks + 1'b1;
                SUBMIT: if (cmd_ready) state <= ACTIVE;
                ACTIVE: if (done_valid) begin
                    final_status <= status;
                    state <= quarantine ? LOCKED : RELEASE;
                end
                RELEASE: if (release_ready) state <= COMPLETE;
                COMPLETE: if (host_ack) begin
                    state <= IDLE;
                    final_status <= 0;
                end
                LOCKED: begin end
                default: state <= LOCKED;
            endcase
        end
    end
endmodule
