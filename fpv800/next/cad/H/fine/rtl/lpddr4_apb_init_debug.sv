// -----------------------------------------------------------------------------
// lpddr4_apb_init_debug.sv
//
// Minimal APB bring-up sequencer for the Lattice LPDDR4 Memory Controller.
// It mirrors the vendor driver init sequence closely enough for board debug:
//   1. Wait for the controller PLL lock indication.
//   2. Poll STATUS_REG until phy_ready is set.
//   3. Write TRN_OP_REG = 0xff for full initialization/training.
//   4. Write RESET_REG  = 0x03 to release training engine and CPU reset.
//   5. Poll CLK_CHANGE_REG, STATUS_REG, and INT_STATUS_REG.
// -----------------------------------------------------------------------------

module lpddr4_apb_init_debug (
    input  logic        clk_i,
    input  logic        reset_n_i,
    input  logic        pll_lock_i,
    input  logic        init_done_i,
    input  logic        trn_err_i,

    output logic        apb_penable_o,
    output logic        apb_psel_o,
    output logic        apb_pwrite_o,
    output logic [11:0] apb_paddr_o,
    output logic [31:0] apb_pwdata_o,
    input  logic        apb_pready_i,
    input  logic        apb_pslverr_i,
    input  logic [31:0] apb_prdata_i,

    output logic [7:0]  phase_o,
    output logic [31:0] clk_change_reg_o,
    output logic [31:0] status_reg_o,
    output logic [31:0] int_status_reg_o,
    output logic        started_o,
    output logic        apb_error_o,
    output logic        timeout_o
);

    localparam logic [11:0] RESET_REG      = 12'h004;
    localparam logic [11:0] INT_STATUS_REG = 12'h010;
    localparam logic [11:0] CLK_CHANGE_REG = 12'h01c;
    localparam logic [11:0] TRN_OP_REG     = 12'h020;
    localparam logic [11:0] STATUS_REG     = 12'h024;

    localparam logic [31:0] TRN_EN         = 32'h0000_00ff;
    localparam logic [31:0] OUT_OF_RESET   = 32'h0000_0003;
    localparam logic [31:0] LPDDR_PHY_READY = 32'h0000_0001;
    localparam logic [31:0] LPDDR_DONE_BITS = 32'h0000_001f;
    localparam logic [31:0] LPDDR_ERR_BITS  = 32'h0000_0f00;
    localparam int unsigned POLL_GAP_MSB   = 23; // ~93 ms at 90 MHz.
    localparam int unsigned TIMEOUT_MSB    = 20; // ~12 ms at 90 MHz.

    typedef enum logic [7:0] {
        PH_RESET           = 8'h00,
        PH_WAIT_PLL        = 8'h01,
        PH_READ_CLK_SETUP  = 8'h02,
        PH_READ_CLK_ACCESS = 8'h03,
        PH_READ_ST_SETUP   = 8'h04,
        PH_READ_ST_ACCESS  = 8'h05,
        PH_WRITE_TRN_SETUP = 8'h06,
        PH_WRITE_TRN_ACCESS= 8'h07,
        PH_WRITE_RST_SETUP = 8'h08,
        PH_WRITE_RST_ACCESS= 8'h09,
        PH_POLL_GAP        = 8'h0a,
        PH_POLL_CLK_SETUP  = 8'h0b,
        PH_POLL_CLK_ACCESS = 8'h0c,
        PH_POLL_ST_SETUP   = 8'h0d,
        PH_POLL_ST_ACCESS  = 8'h0e,
        PH_POLL_INT_SETUP  = 8'h0f,
        PH_POLL_INT_ACCESS = 8'h10,
        PH_DONE            = 8'h11,
        PH_WAIT_PHY_GAP    = 8'h12,
        PH_ERROR           = 8'hee
    } phase_t;

    phase_t      phase_q;
    logic [POLL_GAP_MSB:0] delay_q;
    logic [TIMEOUT_MSB:0]  timeout_q;
    logic [2:0]            pll_lock_sync_q;
    logic [2:0]            init_done_sync_q;
    logic [2:0]            trn_err_sync_q;

    assign phase_o = phase_q;

    always_ff @(posedge clk_i or negedge reset_n_i) begin
        if (!reset_n_i) begin
            phase_q          <= PH_RESET;
            delay_q          <= '0;
            timeout_q        <= '0;
            pll_lock_sync_q  <= 3'b000;
            init_done_sync_q <= 3'b000;
            trn_err_sync_q   <= 3'b000;
            apb_penable_o    <= 1'b0;
            apb_psel_o       <= 1'b0;
            apb_pwrite_o     <= 1'b0;
            apb_paddr_o      <= 12'h000;
            apb_pwdata_o     <= 32'h0000_0000;
            clk_change_reg_o <= 32'h0000_0000;
            status_reg_o     <= 32'h0000_0000;
            int_status_reg_o <= 32'h0000_0000;
            started_o        <= 1'b0;
            apb_error_o      <= 1'b0;
            timeout_o        <= 1'b0;
        end else begin
            pll_lock_sync_q  <= {pll_lock_sync_q[1:0], pll_lock_i};
            init_done_sync_q <= {init_done_sync_q[1:0], init_done_i};
            trn_err_sync_q   <= {trn_err_sync_q[1:0], trn_err_i};

            apb_psel_o    <= 1'b0;
            apb_penable_o <= 1'b0;
            apb_pwrite_o  <= 1'b0;
            apb_paddr_o   <= 12'h000;
            apb_pwdata_o  <= 32'h0000_0000;

            if (apb_psel_o && apb_penable_o && !apb_pready_i) begin
                timeout_q <= timeout_q + {{TIMEOUT_MSB{1'b0}}, 1'b1};
                if (timeout_q[TIMEOUT_MSB]) begin
                    timeout_o <= 1'b1;
                    phase_q   <= PH_ERROR;
                end
            end else begin
                timeout_q <= '0;
            end

            if (apb_psel_o && apb_penable_o && apb_pready_i && apb_pslverr_i) begin
                apb_error_o <= 1'b1;
                phase_q     <= PH_ERROR;
            end else begin
                unique case (phase_q)
                    PH_RESET: begin
                        started_o <= 1'b0;
                        delay_q   <= '0;
                        phase_q   <= PH_WAIT_PLL;
                    end

                    PH_WAIT_PLL: begin
                        if (pll_lock_sync_q[2]) begin
                            phase_q <= PH_READ_CLK_SETUP;
                        end
                    end

                    PH_READ_CLK_SETUP: begin
                        apb_psel_o   <= 1'b1;
                        apb_paddr_o  <= CLK_CHANGE_REG;
                        phase_q      <= PH_READ_CLK_ACCESS;
                    end

                    PH_READ_CLK_ACCESS: begin
                        apb_psel_o    <= 1'b1;
                        apb_penable_o <= 1'b1;
                        apb_paddr_o   <= CLK_CHANGE_REG;
                        if (apb_pready_i) begin
                            clk_change_reg_o <= apb_prdata_i;
                            phase_q          <= PH_READ_ST_SETUP;
                        end
                    end

                    PH_READ_ST_SETUP: begin
                        apb_psel_o   <= 1'b1;
                        apb_paddr_o  <= STATUS_REG;
                        phase_q      <= PH_READ_ST_ACCESS;
                    end

                    PH_READ_ST_ACCESS: begin
                        apb_psel_o    <= 1'b1;
                        apb_penable_o <= 1'b1;
                        apb_paddr_o   <= STATUS_REG;
                        if (apb_pready_i) begin
                            status_reg_o <= apb_prdata_i;
                            if ((apb_prdata_i & LPDDR_PHY_READY) != 32'h0000_0000) begin
                                phase_q <= PH_WRITE_TRN_SETUP;
                            end else begin
                                delay_q <= '0;
                                phase_q <= PH_WAIT_PHY_GAP;
                            end
                        end
                    end

                    PH_WAIT_PHY_GAP: begin
                        delay_q <= delay_q + {{POLL_GAP_MSB{1'b0}}, 1'b1};
                        if (delay_q[POLL_GAP_MSB]) begin
                            delay_q <= '0;
                            phase_q <= PH_READ_ST_SETUP;
                        end
                    end

                    PH_WRITE_TRN_SETUP: begin
                        apb_psel_o   <= 1'b1;
                        apb_pwrite_o <= 1'b1;
                        apb_paddr_o  <= TRN_OP_REG;
                        apb_pwdata_o <= TRN_EN;
                        phase_q      <= PH_WRITE_TRN_ACCESS;
                    end

                    PH_WRITE_TRN_ACCESS: begin
                        apb_psel_o    <= 1'b1;
                        apb_penable_o <= 1'b1;
                        apb_pwrite_o  <= 1'b1;
                        apb_paddr_o   <= TRN_OP_REG;
                        apb_pwdata_o  <= TRN_EN;
                        if (apb_pready_i) begin
                            phase_q <= PH_WRITE_RST_SETUP;
                        end
                    end

                    PH_WRITE_RST_SETUP: begin
                        apb_psel_o   <= 1'b1;
                        apb_pwrite_o <= 1'b1;
                        apb_paddr_o  <= RESET_REG;
                        apb_pwdata_o <= OUT_OF_RESET;
                        phase_q      <= PH_WRITE_RST_ACCESS;
                    end

                    PH_WRITE_RST_ACCESS: begin
                        apb_psel_o    <= 1'b1;
                        apb_penable_o <= 1'b1;
                        apb_pwrite_o  <= 1'b1;
                        apb_paddr_o   <= RESET_REG;
                        apb_pwdata_o  <= OUT_OF_RESET;
                        if (apb_pready_i) begin
                            started_o <= 1'b1;
                            delay_q   <= '0;
                            phase_q   <= PH_POLL_GAP;
                        end
                    end

                    PH_POLL_GAP: begin
                        delay_q <= delay_q + {{POLL_GAP_MSB{1'b0}}, 1'b1};
                        if (init_done_sync_q[2]) begin
                            delay_q <= '0;
                            phase_q <= PH_POLL_CLK_SETUP;
                        end else if (((status_reg_o & LPDDR_DONE_BITS) == LPDDR_DONE_BITS) ||
                            ((status_reg_o & LPDDR_ERR_BITS) != 32'h0000_0000)) begin
                            phase_q <= PH_DONE;
                        end else if (delay_q[POLL_GAP_MSB]) begin
                            delay_q <= '0;
                            phase_q <= PH_POLL_CLK_SETUP;
                        end
                    end

                    PH_POLL_CLK_SETUP: begin
                        apb_psel_o  <= 1'b1;
                        apb_paddr_o <= CLK_CHANGE_REG;
                        phase_q     <= PH_POLL_CLK_ACCESS;
                    end

                    PH_POLL_CLK_ACCESS: begin
                        apb_psel_o    <= 1'b1;
                        apb_penable_o <= 1'b1;
                        apb_paddr_o   <= CLK_CHANGE_REG;
                        if (apb_pready_i) begin
                            clk_change_reg_o <= apb_prdata_i;
                            phase_q          <= PH_POLL_ST_SETUP;
                        end
                    end

                    PH_POLL_ST_SETUP: begin
                        apb_psel_o  <= 1'b1;
                        apb_paddr_o <= STATUS_REG;
                        phase_q     <= PH_POLL_ST_ACCESS;
                    end

                    PH_POLL_ST_ACCESS: begin
                        apb_psel_o    <= 1'b1;
                        apb_penable_o <= 1'b1;
                        apb_paddr_o   <= STATUS_REG;
                        if (apb_pready_i) begin
                            status_reg_o <= apb_prdata_i;
                            if (((apb_prdata_i & LPDDR_DONE_BITS) == LPDDR_DONE_BITS) ||
                                ((apb_prdata_i & LPDDR_ERR_BITS) != 32'h0000_0000)) begin
                                phase_q <= PH_POLL_INT_SETUP;
                            end else begin
                                phase_q <= PH_POLL_INT_SETUP;
                            end
                        end
                    end

                    PH_POLL_INT_SETUP: begin
                        apb_psel_o  <= 1'b1;
                        apb_paddr_o <= INT_STATUS_REG;
                        phase_q     <= PH_POLL_INT_ACCESS;
                    end

                    PH_POLL_INT_ACCESS: begin
                        apb_psel_o    <= 1'b1;
                        apb_penable_o <= 1'b1;
                        apb_paddr_o   <= INT_STATUS_REG;
                        if (apb_pready_i) begin
                            int_status_reg_o <= apb_prdata_i;
                            if (init_done_sync_q[2] ||
                                ((status_reg_o & LPDDR_DONE_BITS) == LPDDR_DONE_BITS) ||
                                ((status_reg_o & LPDDR_ERR_BITS) != 32'h0000_0000)) begin
                                phase_q <= PH_DONE;
                            end else begin
                                phase_q <= PH_POLL_GAP;
                            end
                        end
                    end

                    PH_DONE: begin
                        phase_q <= PH_DONE;
                    end

                    default: begin
                        phase_q <= PH_ERROR;
                    end
                endcase
            end
        end
    end

endmodule
