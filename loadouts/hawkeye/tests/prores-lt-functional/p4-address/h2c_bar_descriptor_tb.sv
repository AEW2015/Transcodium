module h2c_bar_descriptor_tb;
    localparam logic [11:0] HOST_LO = 'h410, HOST_HI = 'h418, SPAN = 'h420,
        LENGTH = 'h428, TARGET = 'h430, GO = 'h438, STATUS = 'h440,
        COMPLETED_BYTES = 'h448, ACK = 'h450;

    typedef struct packed {
        logic [31:0] bar_readdata;
        logic bar_selected, dma_busy, reserve_valid, reserve_bank, reserve_slot;
        logic release_valid, release_ok;
        logic [31:0] release_length;
        logic cmd_valid, slot_granted, cmd_bank, cmd_slot;
        logic [63:0] cmd_host_base;
        logic [31:0] cmd_host_span, cmd_length;
        logic done_ready;
    } ports_t;

    logic clk = 0, reset_n = 1;
    logic [11:0] bar_address = 0;
    logic bar_write = 0;
    logic [31:0] bar_writedata = 0;
    logic reserve_ready = 0, release_ready = 0, cmd_ready = 0, done_valid = 0, quarantine = 0;
    logic [2:0] status = 0;
    ports_t control, revised;
    int checked = 0, immediate_reads = 0;

`define H2C_BAR_PORTS(result) \
    .clk, .reset_n, .bar_address, .bar_write, .bar_writedata, .reserve_ready, .release_ready, \
    .cmd_ready, .done_valid, .quarantine, .status, \
    .bar_readdata(result.bar_readdata), .bar_selected(result.bar_selected), .dma_busy(result.dma_busy), \
    .reserve_valid(result.reserve_valid), .reserve_bank(result.reserve_bank), .reserve_slot(result.reserve_slot), \
    .release_valid(result.release_valid), .release_ok(result.release_ok), .release_length(result.release_length), \
    .cmd_valid(result.cmd_valid), .slot_granted(result.slot_granted), .cmd_bank(result.cmd_bank), \
    .cmd_slot(result.cmd_slot), .cmd_host_base(result.cmd_host_base), .cmd_host_span(result.cmd_host_span), \
    .cmd_length(result.cmd_length), .done_ready(result.done_ready)
    hawkeye_dma_h2c_bar #(.RESERVE_TIMEOUT(3)) reference_bar (`H2C_BAR_PORTS(control));
    hawkeye_dma_h2c_bar_staged #(.RESERVE_TIMEOUT(3)) candidate_bar (`H2C_BAR_PORTS(revised));
`undef H2C_BAR_PORTS

    task automatic exact;
        assert (control === revised) else $fatal(1, "cycle %0d control=%h candidate=%h", checked, control, revised);
    endtask

    task automatic step(input logic [11:0] address, input logic write = 0, input logic [31:0] data = 0);
        bar_address = address;
        bar_write = write;
        bar_writedata = data;
        #2;
        exact();
        clk = 1;
        #2;
        exact();
        checked++;
        clk = 0;
    endtask

    task automatic read_now(input logic [11:0] address, input logic [31:0] expected);
        bar_address = address;
        bar_write = 0;
        #1;
        exact();
        assert (revised.bar_readdata == expected) else
            $fatal(1, "immediate read at %h got %h, expected %h", address, revised.bar_readdata, expected);
        immediate_reads++;
    endtask

    task automatic posted(input logic [11:0] address, input logic [31:0] data);
        step(address, 1, data);
        read_now(address, data);
    endtask

    task automatic reset_bar;
        reset_n = 0;
        #1;
        exact();
        assert (!revised.dma_busy && revised.cmd_host_base == 0 && revised.cmd_host_span == 0 &&
                revised.cmd_length == 0 && !revised.reserve_bank && !revised.reserve_slot) else
            $fatal(1, "descriptor or owner remained visible through reset");
        step(STATUS);
        reset_n = 1;
    endtask

    initial begin
        reset_bar();
        posted(HOST_LO, 'h13579bdf);
        posted(HOST_LO, 'h2468ace0);
        posted(HOST_HI, 'hfedcba98);
        posted(SPAN, 4096);
        posted(LENGTH, 256);
        posted(TARGET, 3);
        step(GO, 1, 2);
        assert (!revised.reserve_valid) else $fatal(1, "invalid GO acquired a slot");
        step(TARGET, 1, 2);
        step(GO, 1, 1);
        assert (revised.reserve_valid && !revised.reserve_bank && revised.reserve_slot);
        step(HOST_LO, 1, 'hffffffff);
        step(ACK, 1, 1);
        step(LENGTH, 1, 0);
        reserve_ready = 1;
        step(STATUS);
        reserve_ready = 0;
        assert (revised.cmd_valid && revised.slot_granted && revised.cmd_host_base == 64'hfedcba982468ace0 &&
                revised.cmd_host_span == 4096 && revised.cmd_length == 256) else $fatal(1, "reserve changed descriptor");
        repeat (5) step(STATUS);
        cmd_ready = 1;
        step(STATUS);
        cmd_ready = 0;
        assert (revised.done_ready);
        done_valid = 1;
        step(STATUS);
        done_valid = 0;
        assert (revised.release_valid && revised.release_ok && revised.release_length == 256);
        repeat (4) step(STATUS);
        release_ready = 1;
        step(STATUS);
        release_ready = 0;
        read_now(STATUS, 2);
        read_now(COMPLETED_BYTES, 256);

        // A malformed transaction arrives with the upstream BAR qualifier deasserted.
        step(ACK, 0, 1);
        step(ACK, 1, 2);
        read_now(HOST_LO, 'h2468ace0);
        read_now(STATUS, 2);
        step(ACK, 1, 1);
        read_now(HOST_LO, 0);
        read_now(HOST_HI, 0);
        read_now(SPAN, 0);
        read_now(LENGTH, 256);
        read_now(TARGET, 2);
        posted(HOST_HI, 1);
        step(GO, 1, 1);
        repeat (4) step(STATUS);
        read_now(STATUS, 'h706);
        assert (!revised.release_valid && !revised.cmd_valid);
        step(ACK, 1, 1);
        posted(TARGET, 4);
        step(GO, 1, 1);
        read_now(STATUS, 'h606);
        assert (!revised.reserve_valid && !revised.release_valid);
        step(ACK, 1, 1);
        posted(TARGET, 1);
        posted(HOST_LO, 123);
        posted(SPAN, 1024);
        step(LENGTH, 1, 512);
        step(GO, 1, 1);
        assert (revised.reserve_valid && revised.reserve_bank && !revised.reserve_slot);
        reserve_ready = 1;
        step(STATUS);
        reserve_ready = 0;
        cmd_ready = 1;
        assert (revised.cmd_valid && revised.cmd_length == 512 && revised.cmd_host_base == 123);
        step(STATUS);
        cmd_ready = 0;
        done_valid = 1;
        quarantine = 1;
        status = 3;
        step(STATUS);
        done_valid = 0;
        quarantine = 0;
        read_now(STATUS, 'h30f);
        step(ACK, 1, 1);
        step(HOST_LO, 1, 'habcdef01);
        assert (!revised.release_valid && revised.dma_busy && revised.cmd_host_base == 123);

        reset_bar();
        posted(HOST_LO, 'h11112222);
        reset_bar();
        read_now(HOST_LO, 0);
        read_now(STATUS, 0);
        posted(HOST_LO, 8);
        posted(HOST_HI, 9);
        posted(SPAN, 10);
        posted(LENGTH, 11);
        posted(TARGET, 7);
        step(GO, 1, 1);
        step(ACK, 1, 1);
        reset_bar();
        read_now(HOST_LO, 0);
        read_now(LENGTH, 0);
        read_now(TARGET, 0);
        for (int n = 0; n < 512; n++) step(12'(8*n));
        $display("P4_H2C_BAR_DESCRIPTOR_PASS cycles=%0d immediate_reads=%0d", checked, immediate_reads);
        $finish;
    end
endmodule
