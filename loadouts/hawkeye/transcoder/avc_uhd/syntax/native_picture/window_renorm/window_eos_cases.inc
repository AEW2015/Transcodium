static void eos_cases() {
    Vavc_cabac_window_tb dut;
    dut.clk = 0;
    dut.rst = 1;
    dut.start_valid = dut.cmd_valid = dut.fill_valid = dut.source_end = 0;
    dut.rsp_ready = 1;
    tick(dut);
    dut.rst = 0;

    auto fill = [&](unsigned count, unsigned data) {
        dut.source_end = 0;
        dut.fill_valid = 1;
        dut.fill_count = count;
        dut.fill_data = data;
        dut.eval();
        check(dut.fill_ready, "unexpected directed refill backpressure", 0);
        tick(dut);
        dut.fill_valid = 0;
    };
    fill(8, 0xfe);  // The first eight bits of initial offset 508.
    dut.start_valid = 1;
    dut.eval();
    check(dut.start_ready, "directed initialization was not accepted", 0);
    tick(dut);
    dut.start_valid = 0;
    dut.source_end = 1;
    dut.eval();
    check(dut.truncated && !dut.take_count && !dut.start_done, "short initial offset consumed bits", 0);
    tick(dut);

    fill(7, 0);  // Ninth initialization bit followed by six zero renormalization bits.
    dut.eval();
    check(dut.take_count == 9, "complete initialization did not take exactly nine bits", 0);
    tick(dut);
    check(dut.start_done && !dut.start_error && dut.cod_offset == 508, "directed offset differs", 0);
    dut.cmd_valid = 1;
    dut.cmd_mode = 0;
    dut.cmd_state = 63;
    dut.cmd_mps = 0;
    dut.eval();
    check(dut.cmd_ready && !dut.take_count, "seven-bit LPS partially consumed its short window", 0);
    tick(dut);
    dut.cmd_valid = 0;
    dut.source_end = 1;
    dut.eval();
    check(dut.truncated && !dut.take_count && !dut.rsp_valid && dut.cod_range == 2,
          "short LPS renormalization produced a response or consumed bits", 0);
    tick(dut);
    fill(1, 0x80);
    dut.eval();
    check(dut.take_count == 7, "resumed LPS did not consume the exact seven bits", 0);
    tick(dut);
    check(dut.rsp_valid && dut.rsp_bin && dut.cod_range == 256 && dut.cod_offset == 1,
          "resumed LPS output differs", 0);
    std::cout << "directed_partial_initialization=1 directed_partial_renormalization=1\n";
}
