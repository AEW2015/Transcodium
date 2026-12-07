// Functional bring-up bridge for a codec lane on one native DDR4 EMIF port.
// All ports share the calibrated EMIF user clock. Codec writes are one 32-byte
// beat, and codec reads are incrementing bursts of 32-byte beats.
module hawkeye_emif_bridge #(
    parameter int MEM_WIDTH = 256,
    parameter int MEM_ADDR_WIDTH = 25,
    parameter logic [63:0] BANK_BASE = 64'd0,
    parameter logic [63:0] RANGE_BASE = BANK_BASE,
    parameter logic [63:0] RANGE_SIZE = 64'h0100_0000,
    parameter int READ_CHUNK = 1
) (
    input logic clk,
    input logic reset_n,
    input logic calibrated,
    output logic idle,

    input logic awvalid,
    output logic awready,
    input logic [63:0] awaddr,
    input logic [6:0] awid,
    input logic wvalid,
    output logic wready,
    input logic [255:0] wdata,
    input logic [31:0] wstrb,
    output logic bvalid,
    input logic bready,
    output logic [1:0] bresp,
    output logic [6:0] bid,

    input logic arvalid,
    output logic arready,
    input logic [63:0] araddr,
    input logic [7:0] arlen,
    input logic [6:0] arid,
    output logic rvalid,
    input logic rready,
    output logic rlast,
    output logic [1:0] rresp,
    output logic [6:0] rid,
    output logic [255:0] rdata,

    output logic amm_read,
    output logic amm_write,
    output logic [MEM_ADDR_WIDTH-1:0] amm_address,
    output logic [MEM_WIDTH-1:0] amm_writedata,
    output logic [MEM_WIDTH/8-1:0] amm_byteenable,
    output logic [6:0] amm_burstcount,
    input logic amm_ready,
    input logic amm_readdatavalid,
    input logic [MEM_WIDTH-1:0] amm_readdata
);
    localparam int MEM_BYTES = MEM_WIDTH / 8;
    localparam int MEM_SHIFT = $clog2(MEM_BYTES);
    localparam int FIFO_DEPTH = MEM_WIDTH == 256 ? READ_CHUNK : 1;
    localparam int FIFO_BITS = FIFO_DEPTH > 1 ? $clog2(FIFO_DEPTH) : 1;
    localparam logic [64:0] BANK_END = {1'b0, BANK_BASE} + (65'd1 << (MEM_ADDR_WIDTH + MEM_SHIFT));
    localparam logic [64:0] RANGE_END = {1'b0, RANGE_BASE} + {1'b0, RANGE_SIZE};
    localparam logic [1:0] AXI_OKAY = 2'b00, AXI_SLVERR = 2'b10, AXI_DECERR = 2'b11;

    typedef enum logic [3:0] {
        IDLE, GET_WRITE, CHECK_WRITE, AMM_WRITE, VERIFY_READ, VERIFY_DATA, SEND_B,
        AMM_READ, READ_DATA, SEND_R
    } state_t;
    state_t state;
    logic address_saved, data_saved;
    logic [63:0] address;
    logic [7:0] read_remaining;
    logic [255:0] write_data;
    logic [31:0] write_keep;
    logic [255:0] read_buffer[FIFO_DEPTH];
    logic [FIFO_BITS-1:0] capture_index, response_index;
    logic [6:0] captured_length;
    wire [8:0] remaining_words = {1'b0, read_remaining} + 9'd1;
    wire [6:0] native_length = remaining_words >= 9'(FIFO_DEPTH) ? 7'(FIFO_DEPTH) : remaining_words[6:0];
    wire [63:0] relative_address = address - BANK_BASE;
    wire [MEM_SHIFT-1:0] lane_offset = relative_address[MEM_SHIFT-1:0];
    wire [MEM_WIDTH-1:0] positioned_read = amm_readdata >> {lane_offset, 3'b000};
    wire [255:0] read_data = positioned_read[255:0];

    function automatic logic valid_span(input logic [63:0] start_address, input logic [8:0] beats);
        logic [64:0] finish;
        finish = {1'b0, start_address} + {51'd0, beats, 5'b00000};
        return start_address[4:0] == 0 && start_address >= BANK_BASE && start_address >= RANGE_BASE &&
               finish <= BANK_END && finish <= RANGE_END;
    endfunction

    function automatic logic written_bytes_match(input logic [255:0] expected, input logic [255:0] observed,
                                                  input logic [31:0] keep);
        logic match;
        match = 1;
        for (int lane = 0; lane < 32; lane++)
            if (keep[lane] && expected[lane*8 +: 8] != observed[lane*8 +: 8])
                match = 0;
        return match;
    endfunction

    assign idle = calibrated && state == IDLE;
    assign awready = calibrated && (state == IDLE || state == GET_WRITE) && !address_saved;
    assign wready = calibrated && (state == IDLE || state == GET_WRITE) && !data_saved;
    assign arready = idle && !awvalid && !wvalid;
    assign bvalid = state == SEND_B;
    assign rvalid = state == SEND_R;
    assign rlast = state == SEND_R && read_remaining == 0;
    assign rdata = rvalid && rresp == AXI_OKAY ? read_buffer[response_index] : '0;

    assign amm_read = calibrated && (state == VERIFY_READ || state == AMM_READ);
    assign amm_write = calibrated && state == AMM_WRITE;
    assign amm_address = relative_address[MEM_SHIFT +: MEM_ADDR_WIDTH];
    assign amm_writedata = MEM_WIDTH'(write_data) << {lane_offset, 3'b000};
    assign amm_byteenable = amm_write ? MEM_BYTES'(write_keep) << lane_offset : '1;
    assign amm_burstcount = state == AMM_READ ? native_length : 7'd1;

    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            state <= IDLE;
            address_saved <= 0;
            data_saved <= 0;
            address <= '0;
            bid <= '0;
            bresp <= AXI_OKAY;
            write_data <= '0;
            write_keep <= '0;
            read_remaining <= '0;
            rid <= '0;
            rresp <= AXI_OKAY;
            capture_index <= '0;
            response_index <= '0;
            captured_length <= '0;
        end else begin
            if (awvalid && awready) begin
                address_saved <= 1;
                address <= awaddr;
                bid <= awid;
            end
            if (wvalid && wready) begin
                data_saved <= 1;
                write_data <= wdata;
                write_keep <= wstrb;
            end
            case (state)
                IDLE: begin
                    if (arvalid && arready) begin
                        address <= araddr;
                        rid <= arid;
                        read_remaining <= arlen;
                        if (valid_span(araddr, {1'b0, arlen} + 9'd1)) begin
                            rresp <= AXI_OKAY;
                            state <= AMM_READ;
                        end else begin
                            rresp <= AXI_DECERR;
                            state <= SEND_R;
                        end
                    end else if ((awvalid && awready) || (wvalid && wready)) begin
                        state <= GET_WRITE;
                    end
                end
                GET_WRITE: if (address_saved && data_saved) state <= CHECK_WRITE;
                CHECK_WRITE: begin
                    if (!valid_span(address, 9'd1)) begin
                        bresp <= AXI_DECERR;
                        state <= SEND_B;
                    end else if (write_keep == 0) begin
                        bresp <= AXI_OKAY;
                        state <= SEND_B;
                    end else begin
                        state <= AMM_WRITE;
                    end
                end
                AMM_WRITE: if (amm_write && amm_ready) state <= VERIFY_READ;
                VERIFY_READ: if (amm_read && amm_ready) state <= VERIFY_DATA;
                VERIFY_DATA: if (amm_readdatavalid) begin
                    bresp <= written_bytes_match(write_data, read_data, write_keep) ? AXI_OKAY : AXI_SLVERR;
                    state <= SEND_B;
                end
                SEND_B: if (bready) begin
                    address_saved <= 0;
                    data_saved <= 0;
                    state <= IDLE;
                end
                AMM_READ: if (amm_read && amm_ready) begin
                    capture_index <= 0;
                    response_index <= 0;
                    captured_length <= native_length;
                    state <= READ_DATA;
                end
                READ_DATA: if (amm_readdatavalid) begin
                    read_buffer[capture_index] <= read_data;
                    if (7'(capture_index) + 7'd1 == captured_length)
                        state <= SEND_R;
                    else
                        capture_index <= capture_index + 1'b1;
                end
                SEND_R: if (rready) begin
                    if (read_remaining == 0) begin
                        state <= IDLE;
                    end else begin
                        read_remaining <= read_remaining - 8'd1;
                        if (rresp == AXI_OKAY) begin
                            address <= address + 64'd32;
                            if (7'(response_index) + 7'd1 == captured_length)
                                state <= AMM_READ;
                            else
                                response_index <= response_index + 1'b1;
                        end
                    end
                end
                default: state <= IDLE;
            endcase
        end
    end
endmodule
