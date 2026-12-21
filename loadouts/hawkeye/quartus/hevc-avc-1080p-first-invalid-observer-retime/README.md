# P8 passive first-invalid observer retime

This profile stages only the physical P8 first-invalid observer. Two replaceable Bank A registers capture the return identity and payload before looking up the corresponding write-pool fields. The stored observer also decodes the eight legal masks on its capture edge. The two added memory-clock cycles delay trace visibility. The PIO requests, returned B responses, codec entry and CSR layout remain identical in the bounded model.

Use the original and retimed recipes with the same externally supplied Quartus assets. Each preparation verifies the provider manifests and every local source or external QIP before creating the project. Keep programming files and generated vendor IP in local build directories.

```sh
PREPARE=loadouts/hawkeye/quartus/prepare.py
python3 "$PREPARE" "$HAWKEYE_ASSETS" "$SCRATCH/p8-control" \
    --profile hevc-avc-1080p-first-invalid
python3 "$PREPARE" "$HAWKEYE_ASSETS" "$SCRATCH/p8-observer-retime" \
    --profile hevc-avc-1080p-first-invalid-observer-retime
python3 loadouts/hawkeye/tests/p8-first-au/replay_observer_retime.py \
    "$SCRATCH/p8-control" "$SCRATCH/p8-observer-retime" "$SCRATCH/p8-observer-proof"
```

The test uses Verilator and the existing synthetic 1,945-byte HEVC Annex B fixture. It checks two adjacent native verification events, unchanged functional B fence cycles and metadata, the first fault among adjacent mask/address errors, all 672 legacy CSR words, and four integrated PIO scenarios. The generated receipt pins the simulated RTL, both recipe manifests and transcripts.

Run the dedicated TimeQuest audit against the fitted retimed revision before interpreting physical observer fields.

```sh
quartus_sta -t "$AUDIT_SCRIPT" hawkeye_prores_av1_fit "$SCRATCH/p8-observer-sta"
```

Set `AUDIT_SCRIPT` to the absolute path of the sibling `audit_pipeline_timing.tcl` and invoke it from the fitted project directory. It records setup and hold for each observer register group at all four operating corners. A missing selector or timing path requires checking synthesis aliases or pruning against the actual netlist. Track Bank A observer timing, JTAG bundled trace crossings and overall application timing as separate evidence.
