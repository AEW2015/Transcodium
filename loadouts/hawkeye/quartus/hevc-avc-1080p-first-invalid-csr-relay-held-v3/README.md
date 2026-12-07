# P8 passive observer with held CSR reply

The source-only P8 profile uses the already registered read-window command to classify the packet start. At write-pool insertion it shadows the packet position and predecodes the byte mask. A local register separates first-fault selection from payload publication. The stored-trace JTAG endpoint holds the selected reply for three Bank A cycles before capture and cancels pending valid state on reset. The other two trace endpoints retain their direct readout.

The prior fitted diagnostic still had both observer and upstream CSR setup violations. This profile has a new source identity and awaits routed qualification. Its QSF and SDC inputs retain the published CSR relay recipe bytes.

Use the same pinned Quartus assets to prepare both projects. The existing synthetic 1,945-byte fixture supplies the ordered upload and scratch read oracle.

```sh
PREPARE=loadouts/hawkeye/quartus/prepare.py
python3 "$PREPARE" "$HAWKEYE_ASSETS" "$SCRATCH/p8-control" \
    --profile hevc-avc-1080p-first-invalid
python3 "$PREPARE" "$HAWKEYE_ASSETS" "$SCRATCH/p8-held-csr" \
    --profile hevc-avc-1080p-first-invalid-csr-relay-held-v3
python3 loadouts/hawkeye/tests/p8-first-au/replay_passive_held.py \
    "$SCRATCH/p8-control" "$SCRATCH/p8-held-csr" "$SCRATCH/p8-held-proof"
```

The Verilator test compares adjacent verification events and the original functional B fences. It checks all 672 legacy CSR words, first-fault ordering under adjacent mask or address faults, and four integrated PIO scenarios. A separate read-window test checks the registered packet offer against the original acceptance predicate, including boundary and decode-error requests. The actual JTAG scan and mailbox compare 61 CSR replies, the three-cycle stable data window and cancellation of an in-flight reply by reset. [Held CSR source-model receipt](held-readout-model.json)

The optional `timing/held_response_sdc.tcl` is outside the project file inventory. Do not include it in a fitted profile unless the exact 32 local source and destination registers bind to the same 5 ns Bank A clock and the timing review approves the protocol-backed exception. The proposed setup-3 and hold-2 checks describe the modeled held-data interface only. Use `timing/audit_held_data.tcl` to inspect the routed relationship and `timing/audit_v2_observer.tcl` to check observer sampling and first-fault paths. Check the JTAG bundled crossings and application timing separately.

The independently materialized replay passed all four PIO cases and the registered packet boundary checks. Both functional B fences stayed at cycles 27 and 28. All 672 legacy CSR words and 61 held readout replies matched. [Portable combined-model receipt](model-comparison.json)
