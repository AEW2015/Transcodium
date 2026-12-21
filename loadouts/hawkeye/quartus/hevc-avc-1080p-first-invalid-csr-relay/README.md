# P8 first-invalid observer and CSR response pipeline

This profile carries the two-cycle Bank A verification observer, the arrival-edge byte-mask predecode, and a banked CSR readout for diagnostic instance 21. The readout snapshots the selected low address in each bank, selects the bank on the next cycle and forwards the sampled payload through a separate register. The target response takes three Bank A cycles from request acceptance. Instance 22 and 23 retain the original one-cycle response. The host mailbox still permits one outstanding transaction and uses the existing JTAG acknowledgment protocol.

The prior physical retry uploaded all 487 words and completed the tagged frame with status `0x96` and zero bytes. Instance 21 changed bits in constant schema and extent registers. The routed instance-21 Bank A response path missed setup on the same four bit columns and the instance-22 and 23 readouts passed the audited local checks. The included physical receipts do not establish where the packet became corrupted.

Prepare both profiles with the same pinned external Quartus assets and run the bounded synthetic CSR tests.

```sh
PREPARE=loadouts/hawkeye/quartus/prepare.py
python3 "$PREPARE" "$HAWKEYE_ASSETS" "$SCRATCH/p8-control" \
    --profile hevc-avc-1080p-first-invalid
python3 "$PREPARE" "$HAWKEYE_ASSETS" "$SCRATCH/p8-csr-relay" \
    --profile hevc-avc-1080p-first-invalid-csr-relay
python3 loadouts/hawkeye/tests/p8-first-au/replay_csr_readout.py \
    "$SCRATCH/p8-control" "$SCRATCH/p8-csr-relay" "$SCRATCH/p8-readout-proof"
```

The simulation exercises the actual scan and mailbox with successive addresses, exact constant schema and extent, a live CSR update on the acceptance edge, held replies, out-of-range reads, and write rejection. The two other instances check every address, reply status, acknowledgment and latency against the original prepared source.

Run both dedicated audits from the fitted project directory. Use the absolute path of this recipe directory for `P8_RECIPE`.

```sh
quartus_sta -t "$P8_RECIPE/audit_pipeline_timing.tcl" hawkeye_prores_av1_fit "$SCRATCH/p8-observer-sta"
quartus_sta -t "$P8_RECIPE/audit_candidate_readout.tcl" hawkeye_prores_av1_fit "$SCRATCH/p8-readout-sta"
```

The first checks observation sampling, counter and first-fault paths. The second checks the instance-21 CSR capture banks, selected response, relay, mailbox-hold and JTAG endpoints alongside instances 22 and 23. Verify the reported selectors and paths for each relevant bank and control register at all four corners. Keep the Bank A local paths, the existing bundled JTAG crossing checks and overall application timing as separate results. The original `response_data[22]` to `response_hold[22]` delay was dominated by routing. The new relay needs a new routed measurement.
