# Scope this file to lpddr_calibration_gate.
set_false_path -to [get_pins -of_objects [get_cells -hier -regexp {(^|/)cal_sync_reg\[0\]$}] -filter {REF_PIN_NAME == D}]
