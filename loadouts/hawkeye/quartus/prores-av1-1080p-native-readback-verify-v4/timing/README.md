# ProRes V4 routed timing checks

Run both scripts from the fitted Quartus project. Set `TIMING_DIR` to this directory and `AUDIT_OUT` to a new evidence directory.

```sh
quartus_sta -t "$TIMING_DIR/audit_p1_v4_bank_a.tcl" hawkeye_prores_av1_fit "$AUDIT_OUT/bank-a"
quartus_sta -t "$TIMING_DIR/audit_p1_v4_hip.tcl" hawkeye_prores_av1_fit \
  "$TIMING_DIR/hip-settings.tsv" "$AUDIT_OUT/hip"
```

The first check reports BAR completion, Bank A write IDs, write control and DDR readback comparison. The old return-valid path into the readback comparison must be absent at each corner. The second check inventories the four relocated PCIe captures and any fitted copies. It reports the four physical receive-error paths and any other direct hard-IP setup or hold failures. The full TimeQuest summary supplies the clock-domain timing gate. [Routed receipt](../../../../../benchmarks/hawkeye/prores-av1-1080-native-readback-verify-v4-fit.json)
