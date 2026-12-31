// HawkEye 5B23 profile: Si5338 CLK1 to W24 (156.25 MHz), CLK3 to L3 (200 MHz).
module hawkeye_si5338_startup #(
    parameter int CLOCKS_PER_MS = 125000
) (
    input logic clk, reset_n,
    inout wire clock_scl, clock_sda,
    output logic done, fault,
    output logic [7:0] fault_register
);
    typedef enum logic [2:0] { CHECK, MASK_WRITE, RESET_PLL, COPY_FCAL, POLL, DELAY, END_PROFILE } op_t;
    typedef struct packed {
        op_t op;
        logic [7:0] regno, value, mask;
    } step_t;
    typedef enum logic [2:0] { FETCH, READ_START, READ_WAIT, WRITE_START, WRITE_WAIT, PAUSE } state_t;

    function automatic step_t profile(input logic [6:0] index);
        case (index)
            7'd0: return '{CHECK, 8'd255, 8'h00, 8'hff};
            7'd1: return '{CHECK, 8'd2, 8'h26, 8'hff};
            7'd2: return '{CHECK, 8'd3, 8'h08, 8'hf8};
            7'd3: return '{CHECK, 8'd36, 8'h00, 8'h07};
            7'd4: return '{CHECK, 8'd38, 8'h00, 8'h07};
            7'd5: return '{MASK_WRITE, 8'd230, 8'h1f, 8'h1f};
            7'd6: return '{MASK_WRITE, 8'd241, 8'he5, 8'hff};
            7'd7: return '{MASK_WRITE, 8'd6, 8'h00, 8'he2};
            7'd8: return '{MASK_WRITE, 8'd28, 8'h08, 8'hdc};
            7'd9: return '{MASK_WRITE, 8'd29, 8'h08, 8'hff};
            7'd10: return '{MASK_WRITE, 8'd34, 8'hc0, 8'hff};
            7'd11: return '{MASK_WRITE, 8'd35, 8'h80, 8'hc0};
            7'd12: return '{MASK_WRITE, 8'd39, 8'h07, 8'h1f};
            7'd13: return '{MASK_WRITE, 8'd42, 8'h27, 8'h3f};
            7'd14: return '{MASK_WRITE, 8'd48, 8'h2f, 8'hff};
            7'd15: return '{MASK_WRITE, 8'd49, 8'h10, 8'hff};
            7'd16: return '{MASK_WRITE, 8'd50, 8'hc5, 8'hff};
            7'd17: return '{MASK_WRITE, 8'd51, 8'h07, 8'hff};
            7'd18: return '{MASK_WRITE, 8'd86, 8'h00, 8'hff};
            7'd19: return '{MASK_WRITE, 8'd87, 8'h04, 8'hff};
            7'd20: return '{MASK_WRITE, 8'd88, 8'h00, 8'hff};
            7'd21: return '{MASK_WRITE, 8'd89, 8'h00, 8'hff};
            7'd22: return '{MASK_WRITE, 8'd90, 8'h00, 8'hff};
            7'd23: return '{MASK_WRITE, 8'd91, 8'h00, 8'hff};
            7'd24: return '{MASK_WRITE, 8'd92, 8'h01, 8'hff};
            7'd25: return '{MASK_WRITE, 8'd93, 8'h00, 8'hff};
            7'd26: return '{MASK_WRITE, 8'd94, 8'h00, 8'hff};
            7'd27: return '{MASK_WRITE, 8'd95, 8'h00, 8'h3f};
            7'd28: return '{MASK_WRITE, 8'd97, 8'h00, 8'hff};
            7'd29: return '{MASK_WRITE, 8'd98, 8'h2e, 8'hff};
            7'd30: return '{MASK_WRITE, 8'd99, 8'h00, 8'hff};
            7'd31: return '{MASK_WRITE, 8'd100, 8'h00, 8'hff};
            7'd32: return '{MASK_WRITE, 8'd101, 8'h00, 8'hff};
            7'd33: return '{MASK_WRITE, 8'd102, 8'h00, 8'hff};
            7'd34: return '{MASK_WRITE, 8'd103, 8'h01, 8'hff};
            7'd35: return '{MASK_WRITE, 8'd104, 8'h00, 8'hff};
            7'd36: return '{MASK_WRITE, 8'd105, 8'h00, 8'hff};
            7'd37: return '{MASK_WRITE, 8'd106, 8'h80, 8'hbf};
            7'd38: return '{MASK_WRITE, 8'd116, 8'h80, 8'h80};
            7'd39: return '{MASK_WRITE, 8'd122, 8'h00, 8'hc0};
            7'd40: return '{MASK_WRITE, 8'd32, 8'hc0, 8'hff};
            7'd41: return '{MASK_WRITE, 8'd35, 8'h08, 8'h0c};
            7'd42: return '{MASK_WRITE, 8'd37, 8'h07, 8'h1f};
            7'd43: return '{MASK_WRITE, 8'd40, 8'he0, 8'he0};
            7'd44: return '{MASK_WRITE, 8'd41, 8'h00, 8'h03};
            7'd45: return '{MASK_WRITE, 8'd64, 8'hae, 8'hff};
            7'd46: return '{MASK_WRITE, 8'd65, 8'h05, 8'hff};
            7'd47: return '{MASK_WRITE, 8'd66, 8'h08, 8'hff};
            7'd48: return '{MASK_WRITE, 8'd67, 8'h00, 8'hff};
            7'd49: return '{MASK_WRITE, 8'd68, 8'h00, 8'hff};
            7'd50: return '{MASK_WRITE, 8'd69, 8'h00, 8'hff};
            7'd51: return '{MASK_WRITE, 8'd70, 8'h19, 8'hff};
            7'd52: return '{MASK_WRITE, 8'd71, 8'h00, 8'hff};
            7'd53: return '{MASK_WRITE, 8'd72, 8'h00, 8'hff};
            7'd54: return '{MASK_WRITE, 8'd73, 8'h00, 8'h3f};
            7'd55: return '{MASK_WRITE, 8'd114, 8'h00, 8'hc0};
            7'd56: return '{DELAY, 8'd0, 8'h32, 8'h00};
            7'd57: return '{POLL, 8'd218, 8'h00, 8'h04};
            7'd58: return '{MASK_WRITE, 8'd49, 8'h00, 8'h80};
            7'd59: return '{RESET_PLL, 8'd246, 8'h02, 8'h00};
            7'd60: return '{DELAY, 8'd0, 8'h1e, 8'h00};
            7'd61: return '{MASK_WRITE, 8'd241, 8'h65, 8'hff};
            7'd62: return '{POLL, 8'd218, 8'h00, 8'h15};
            7'd63: return '{COPY_FCAL, 8'd45, 8'heb, 8'hff};
            7'd64: return '{COPY_FCAL, 8'd46, 8'hec, 8'hff};
            7'd65: return '{COPY_FCAL, 8'd47, 8'hed, 8'hff};
            7'd66: return '{MASK_WRITE, 8'd49, 8'h80, 8'h80};
            7'd67: return '{MASK_WRITE, 8'd230, 8'h05, 8'h1f};
            7'd68, 7'd69: return '{DELAY, 8'd0, 8'd175, 8'h00};
            default: return '{END_PROFILE, 8'd0, 8'd0, 8'd0};
        endcase
    endfunction

    state_t state;
    step_t step;
    logic [6:0] index;
    logic [7:0] desired;
    logic [4:0] poll_count;
    logic [31:0] delay_cycles;
    logic start, write_register, verifying;
    logic [7:0] address;
    wire busy, scl_low, sda_low;
    wire [2:0] result;
    wire [7:0] data;
    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION \"FORCED IF ASYNCHRONOUS\"" *)
    logic [1:0] pin_meta, pin_sync;

    assign clock_scl = scl_low ? 1'b0 : 1'bz;
    assign clock_sda = sda_low ? 1'b0 : 1'bz;

    i2c_read_byte #(.ALLOW_WRITE(1'b1)) i2c (
        .clk, .start, .address(7'h71), .offset(address), .write_register, .write_data(desired),
        .scl(pin_sync[1]), .sda(pin_sync[0]), .scl_low, .sda_low, .busy, .result, .data
    );

    task automatic fail;
        fault <= 1'b1;
        fault_register <= address;
    endtask

    task automatic advance;
        state <= FETCH;
        index <= index + 1'b1;
        poll_count <= '0;
    endtask

    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            pin_meta <= '1;
            pin_sync <= '1;
            state <= FETCH;
            index <= '0;
            step <= '0;
            address <= '0;
            desired <= '0;
            delay_cycles <= '0;
            poll_count <= '0;
            start <= 1'b0;
            write_register <= 1'b0;
            verifying <= 1'b0;
            done <= 1'b0;
            fault <= 1'b0;
            fault_register <= '0;
        end else begin
            pin_meta <= {clock_scl, clock_sda};
            pin_sync <= pin_meta;
            start <= 1'b0;
            if (!done && !fault) begin
                case (state)
                    FETCH: begin
                        step <= profile(index);
                        verifying <= 1'b0;
                        state <= READ_START;
                    end
                    READ_START: begin
                        if (step.op == END_PROFILE) done <= 1'b1;
                        else if (step.op == DELAY) begin
                            delay_cycles <= CLOCKS_PER_MS * 32'(step.value);
                            state <= PAUSE;
                        end else if (step.op == RESET_PLL) begin
                            address <= step.regno;
                            desired <= step.value;
                            state <= WRITE_START;
                        end else begin
                            address <= step.op == COPY_FCAL && !verifying ? step.value : step.regno;
                            write_register <= 1'b0;
                            start <= 1'b1;
                            state <= READ_WAIT;
                        end
                    end
                    READ_WAIT: if (!start && !busy) begin
                        if (result != 0) fail();
                        else if (verifying) begin
                            if ((data & step.mask) != (desired & step.mask)) fail();
                            else advance();
                        end else if (step.op == MASK_WRITE) begin
                            desired <= (data & ~step.mask) | (step.value & step.mask);
                            state <= WRITE_START;
                        end else if (step.op == COPY_FCAL) begin
                            desired <= step.regno == 8'd47 ? (8'h14 | (data & 8'h03)) : data;
                            state <= WRITE_START;
                        end else if ((data & step.mask) == (step.value & step.mask)) advance();
                        else if (step.op == POLL && poll_count < 29) begin
                            poll_count <= poll_count + 1'b1;
                            delay_cycles <= CLOCKS_PER_MS * 25;
                            state <= PAUSE;
                        end else fail();
                    end
                    WRITE_START: begin
                        address <= step.regno;
                        write_register <= 1'b1;
                        start <= 1'b1;
                        state <= WRITE_WAIT;
                    end
                    WRITE_WAIT: if (!start && !busy) begin
                        if (result != 0) fail();
                        else if (step.op == RESET_PLL) advance();
                        else begin
                            verifying <= 1'b1;
                            state <= READ_START;
                        end
                    end
                    PAUSE: if (delay_cycles != 0) delay_cycles <= delay_cycles - 1'b1;
                           else if (step.op == POLL) state <= READ_START;
                           else advance();
                    default: fail();
                endcase
            end
        end
    end
endmodule
