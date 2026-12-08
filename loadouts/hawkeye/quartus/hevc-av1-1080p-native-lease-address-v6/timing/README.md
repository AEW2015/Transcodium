# HEVC V6 direct HIP capture audit

Quartus stopped with an internal error before routing this revision. The failure receipt preserves its job identity and the recovery recipe preserves the canonical site assignments. [Original fit receipt](../../../../../benchmarks/hawkeye/hevc-av1-1080-native-lease-address-v6-fit.json) · [Recovery timing audit](../../hevc-av1-1080p-native-lease-address-v6-no-alias-regions/timing/README.md)

The QSF pins 37 canonical captures and constrains three application RX register families. The V5 baseline had 38 failing physical captures because one fitted copy also failed. The post-fit audit discovers the names of surviving copies in the new final snapshot. It checks the canonical sites, copy-family tile regions, four physical RX-error ports, and related-clock setup and hold at all four corners. It also counts direct HIP violations outside the named capture list.

Set `TIMING_DIR` to the absolute path of this directory and run the commands from the prepared Quartus project. The settings readback can run before a fit.

```sh
quartus_sh -t "$TIMING_DIR/verify_settings.tcl" hawkeye_prores_av1_fit "$TIMING_DIR/settings.tsv"
```

After the exact project has completed fitting and assembly, select a new report directory with `REPORT_DIR`.

```sh
quartus_sta -t "$TIMING_DIR/audit_placements.tcl" hawkeye_prores_av1_fit "$TIMING_DIR/settings.tsv" "$REPORT_DIR"
python3 "$TIMING_DIR/verify_postfit.py" "$REPORT_DIR" "$TIMING_DIR/settings.tsv" "$TIMING_DIR/v5-endpoint-inventory.json"
```

The resulting `validated.json` records physical sites and copies, per-corner timing and placement binding. Require the placement assignments to bind and setup and hold to pass at every corner for the direct HIP capture gate. The full TimeQuest summary supplies the remaining clock-domain, recovery, removal and pulse-width checks.
