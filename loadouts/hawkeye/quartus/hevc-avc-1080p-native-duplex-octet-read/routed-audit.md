# P8 mixed-width inference experiment routed audit

Arria 10 fit `75170877…` assembled successfully with SHA-256 `ac1eb5cd81a483083462de5db78362b2292bc6698e928c0ae117e21d8b7cbe53`. Timing fails Bank A setup at −3.081 ns and PCIe setup at −0.782 ns. The physical qualification gate remains closed. [Routed receipt and named paths](../../../../benchmarks/hawkeye/hevc-avc-1080-native-octet-read-fit.json)

The row reader used 49,152 raw storage flip-flops. The compiler inferred none of the intended 16 mixed-width M20Ks. The routed read select drove up to 12,290 physical destinations, and the writer's pending address and data still missed timing into the raw row stores. The largest Bank A setup miss comes from the reader AR address calculation before the DDR address buffer. The PCIe miss comes from the Bank A C2H response FIFO to the terminal-state register.

The named audit also checks that the physical Bank B user clock remains available while the inactive native Bank B H2C, C2H, and arbitration collections are empty. The 12 active payload CDC groups bound. Both CABAC context-init stages have positive setup and hold slack across all four corners.

Run the audit against the final fitted netlist from the corresponding project directory with its Arria 10 license.

```sh
quartus_sta -t "$RECIPE/routed-audit.tcl" hawkeye_prores_av1_fit "$AUDIT_OUTPUT"
```

The resulting `paths.tsv` records distinct setup and hold corner results with detailed timing reports. An empty selector records a missing endpoint even when no matching register exists in the fitted design.
