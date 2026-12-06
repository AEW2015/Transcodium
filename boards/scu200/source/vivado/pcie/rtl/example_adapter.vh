  // The generated example supplies the PCIe hard block and board I/O.
  // Replace its PIO application with the benchmark datapath.
  assign m_axis_cq_tready_bit = m_axis_cq_tready_lite;
  assign m_axis_rc_tready_bit = 1'b1;
  assign s_axis_cc_tlast = 1'b1;
  assign s_axis_cc_tuser = 0;
  assign pcie_cq_np_req = 1'b1;
  assign cfg_power_state_change_ack = cfg_power_state_change_interrupt;
  assign cfg_msg_transmit = 1'b0;
  assign cfg_msg_transmit_type = 0;
  assign cfg_msg_transmit_data = 0;
  assign cfg_fc_sel = 0;
  assign cfg_interrupt_int = 0;
  assign cfg_interrupt_msi_int = 0;

  wire m_axis_cq_tready_lite;
  lite_dma lite_dma_i (
    .clk(user_clk), .reset(user_reset || !user_lnk_up || cfg_flr_in_process[0]),
    .bme(cfg_function_status[2]), .max_payload(cfg_max_payload),
    .max_read_request(cfg_max_read_req),
    .cq_data(m_axis_cq_tdata), .cq_user(m_axis_cq_tuser), .cq_keep(m_axis_cq_tkeep),
    .cq_last(m_axis_cq_tlast), .cq_valid(m_axis_cq_tvalid), .cq_ready(m_axis_cq_tready_lite),
    .cc_data(s_axis_cc_tdata), .cc_keep(s_axis_cc_tkeep),
    .cc_valid(s_axis_cc_tvalid), .cc_ready(s_axis_cc_tready),
    .rq_data(s_axis_rq_tdata), .rq_keep(s_axis_rq_tkeep), .rq_user(s_axis_rq_tuser),
    .rq_last(s_axis_rq_tlast), .rq_valid(s_axis_rq_tvalid), .rq_ready(s_axis_rq_tready),
    .rc_data(m_axis_rc_tdata), .rc_user(m_axis_rc_tuser[42:0]),
    .rc_valid(m_axis_rc_tvalid)
  );
endmodule
