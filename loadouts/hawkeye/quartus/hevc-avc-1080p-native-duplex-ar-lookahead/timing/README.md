# P8 registered-address timing audit

Set `TIMING_DIR` to this directory and run the audit from the exact fitted Quartus project.

```sh
quartus_sta -t "$TIMING_DIR/audit_ar.tcl" hawkeye_prores_av1_fit "$AUDIT_OUT"
```

Check all four corners for the registered AR offer, Bank A payload and return paths, and PCIe C2H terminal and payload paths. Verify that the fitted row store retains all 16 logical 128×32 write and 512×8 read memories. Quartus packed the measured implementation into 14 physical M20K sites. Check the global timing summary as well as the named paths before running a paced hardware test. [Routed timing and mapping](../../../../../benchmarks/hawkeye/hevc-avc-1080-native-ar-lookahead-fit.json)
