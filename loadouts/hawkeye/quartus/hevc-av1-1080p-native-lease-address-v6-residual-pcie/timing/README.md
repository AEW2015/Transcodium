# HEVC V6 residual PCIe placement audit

The exact candidate placed, routed and assembled. Routed qualification remains open. [Exact routed timing and named checks](../../../../../benchmarks/hawkeye/hevc-av1-1080-native-lease-address-v6-residual-pcie-fit.json)

Seven new canonical FF sites target the residual direct HIP captures. The four V5 instance optimizer overrides and their inherited OFF default stay in effect. The RX67 capture moves to the measured donor site to address its application completion path. [Placed donor comparison](placed-donor-selection.json) · [Source preflight](preflight.json)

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
