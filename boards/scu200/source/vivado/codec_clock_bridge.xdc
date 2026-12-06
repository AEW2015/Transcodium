# Scope this file to codec_clock_bridge. XPM retains its own FIFO
# datapath and bus-skew constraints.
set first_stages [get_cells -hier -regexp {(^|/)(codec_flush_sync|pcie_ack_sync|pcie_up_sync|pcie_error_sync)_reg\[0\]$}]
set_false_path -to [get_pins -of_objects $first_stages -filter {REF_PIN_NAME == D}]
