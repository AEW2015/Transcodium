# ProRes V5 routed timing checks

Run from the fitted V5 Quartus project. Set `V5_TIMING` to this directory, `V4_TIMING` to the sibling V4 recipe's `timing` directory and `AUDIT_OUT` to a new evidence directory.

```sh
quartus_sta -t "$V4_TIMING/audit_p1_v4_bank_a.tcl" hawkeye_prores_av1_fit "$AUDIT_OUT/bank-a"
quartus_sta -t "$V4_TIMING/audit_p1_v4_hip.tcl" hawkeye_prores_av1_fit \
  "$V5_TIMING/hip-settings.tsv" "$AUDIT_OUT/hip"
```

The V4 scripts bind the same named Bank A and native PCIe registers. Use the V5 location inventory for the moved link register. The four relocated captures all passed the four-corner setup and hold audit. The full TimeQuest summary also identifies the Bank A range validation and the PCIe requester-ID fabric paths. [Routed receipt](../../../../../benchmarks/hawkeye/prores-av1-1080-native-write-admission-v5-fit.json)
