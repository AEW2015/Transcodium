# HEVC V6 baseline optimizer direct HIP capture audit

The baseline optimizer build placed, routed and assembled. TimeQuest confirmed all 37 canonical capture sites. Global PCIe setup remains negative at −0.182 ns, with −0.581 ns total negative slack. Seven direct HIP captures and one PCIe fabric path still miss setup. [Routed timing and named capture evidence](../../../../../benchmarks/hawkeye/hevc-av1-1080-native-lease-address-v6-baseline-optimizer-fit.json)

This candidate keeps 37 canonical FF sites and restores the four explicit V5 instance optimizer settings. The inherited global default is OFF. The contributing donor QSFs have no explicit override for the 38 measured positive donor captures at their observed sites. The three copy-family regions remain absent. [Placed donor comparison](donor-override-comparison.json) · [Source preflight](preflight.json)

Set `TIMING_DIR` to the absolute path of this directory and run the commands from the prepared Quartus project. The settings readback can run before a fit.

```sh
quartus_sh -t "$TIMING_DIR/verify_settings.tcl" hawkeye_prores_av1_fit "$TIMING_DIR/settings.tsv"
```

After the exact project has completed fitting and assembly, select a new report directory with `REPORT_DIR`.

```sh
quartus_sta -t "$TIMING_DIR/audit_placements.tcl" hawkeye_prores_av1_fit "$TIMING_DIR/timing-settings.tsv" "$REPORT_DIR"
python3 "$TIMING_DIR/verify_postfit.py" "$REPORT_DIR" "$TIMING_DIR/timing-settings.tsv" "$TIMING_DIR/v5-endpoint-inventory.json"
```

The resulting `validated.json` records physical sites and copies, per-corner timing and placement binding. Require the placement assignments to bind and setup and hold to pass at every corner for the direct HIP capture gate. The full TimeQuest summary supplies the remaining clock-domain, recovery, removal and pulse-width checks.
