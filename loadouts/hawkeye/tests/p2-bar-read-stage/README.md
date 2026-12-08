# Native P2 BAR read timing experiment

The ac8c2b63 routed build measures −0.144 ns from `pcie|application|rx_sample[29]` to `completion_data[31]` on the 250 MHz native PCIe fabric clock. The path has seven logic levels and 4.257 ns of data delay. The report traces it through two H2C upload BAR decode levels, a PIO mailbox decode, and the application completion payload mux. RX29 is the TLP format bit that selects the 3-DW or 4-DW offset. RX66 is offset bit 2 for 3-DW requests and participates in both the alignment guard and register decode. Nearby paths miss into completion bits 4, 21, and 25. The separately placed receive-valid input meets setup and hold. [Routed evidence](../../../../benchmarks/hawkeye/hevc-av1-1080-native-rx29-valid-placement-fit.json)

The experiment registers the decoded read address, requester ID, and tag after the existing HIP capture. It captures the selected 32-bit register value on the following cycle and retains the completion under backpressure. Posted writes keep the existing address, payload, qualifiers, and commit cycle. The read incurs one extra PCIe fabric cycle, 4 ns, when the transmitter is ready. The fixed host profile issues one outstanding non-posted BAR read at a time. The read stage can advance and refill on one edge when the prior completion issues.

Prepare the `hevc-av1-1080p-native-lease-address-v6-aw-link-residual-placement-rx29-valid` project using the regular Quartus recipe. Run the test with Python 3.8+ and Icarus Verilog. The runner pins the exact mailbox and native scatter writer RTL, derives the prototype in the new output directory, and runs the original and candidate against the same directed traffic. [Quartus recipes](../../quartus/README.md)

```sh
python3 stage_leaf.py "$P2_PREPARED_PROJECT" "$OUTPUT_DIRECTORY"
```

The test compares all 256 bits and framing for 12 completions and checks two exact-cycle posted writes. It covers 3-DW and 4-DW formats, seven malformed requests, read/write adjacency in both orders, adjacent reads, stable completion data with TX stalled, link loss, reset, and config-invalid writes. The downstream register data in this test comes from a small model. The experiment has no registered hardware profile.

## Joined native replay

The joined P2 candidate carries separate posted-write and registered read addresses through the normal and JTAG mailbox variants, H2C and C2H BAR readers, and the bulk-versus-PIO response selection. The resulting full board-top replay matched all 24 HEVC-to-AV1 packets and both stock decoders. It delivered 32.011 modeled fps with 25.298 ms worst release-to-acknowledgment latency. It kept one picture of peak scheduled backlog and no 50 ms misses, and quarantined the deliberately malformed native completion. The BAR leaf test matched all 12 complete 256-bit responses, the two posted writes, and all seven rejected requests. Unstalled reads add one 4 ns PCIe fabric cycle. [Joined model and timing deltas](joined-model-result.json)

```sh
reader=loadouts/hawkeye/tests/p2-bar-read-stage
python3 "$reader/stage_joined.py" stage "$P2_PREPARED_PROJECT" "$P2_STAGED"
python3 "$reader/stage_joined.py" replay "$P2_STAGED" "$P2_FIXTURE" "$P2_REPLAY" \
  --ffmpeg "$FFMPEG" --verilator "$VERILATOR"
python3 "$reader/stage_joined.py" fit-project "$P2_STAGED" "$MOUNT_SOURCE" "$P2_FIT"
```

The fit recipe verifies the full source QSF and generated asset digests before relocating the host workspace path to `/workspace`. Run `audit_read_stage.tcl` on the completed fit to check the address-admission, readback and requester/tag paths at four corners.

## Integration and timing checks

- Carry a dedicated read address to the legacy wrapper, H2C and C2H BAR readers, and the PIO mailbox. Keep the write address on the posted path. In `hawkeye_payload_fit.svh` select bulk versus PIO from the read address and use the H2C/C2H read decode in `hawkeye_payload_transport.sv`. The register-write selects, C2H ACK, command issue, and native completion receive retain their current qualifiers.
- Check the actual BAR0 address ranges, holes, alignment, byte enables and status snapshot ordering. A following posted write can execute on the edge that the older read captures its data. Check that its new value becomes visible to the subsequent read. Check config loss and reset while each stage holds a request or completion. Check completion stability and re-arbitration with scatter and native read/write TLPs stalled mid-packet.
- Run the 24-picture native model with the existing two decoder oracles. Compare encoded bytes, tag/order, fence and retirement, malformed completion quarantine, and the 50 ms deadline. Report BAR request-to-completion cycle deltas and measured cadence for the new scheduling path.
- Fit the joined candidate and report four-corner setup and hold from the raw RX capture to the read-stage registers and from the read-stage registers to every completion bit. The PCIe direct-input audit should also include the vendor speed captures and the application endpoints that regressed in ac8c2b63.

## Exact farm host preparation

The host preparation checks the joined 24-picture model and confirms that the
fixed firmware contains the same encoded AV1 bytes in order. The pinned host
sources compiled against the farm kernel. The scheduler mock accepted all
19,200 releases and blocked nine injected faults. [Host and scheduler receipt](joined-host-build-result.json)

```sh
python3 "$reader/stage_joined.py" host-build "$P2_FIT" "$P2_REPLAY" "$P2_FIRMWARE" "$P2_HOST"
make -C "$KERNEL_BUILD" M="$P2_HOST" modules
```

From the routed fit directory, run `audit_read_stage.tcl` and
`audit_native_hip_setup.tcl` with the project name and separate report
folders. The farm packager checks both audits, the image, the TimeQuest
summary, and the module receipt before it creates the fixed administrator
bundle. Use a fresh stage for each duration. First run the three-second
profile, verify output and restoration, then run the 600-second profile.

```sh
python3 "$reader/run_farm.py" "$P2_HOST" stage-admin "$P2_FIT" "$BAR_AUDIT" "$HIP_AUDIT" \
  "$P2_MODULE" "$P2_MODULE_RECEIPT" "$P2_STAGE" --seconds "$SECONDS_TO_TEST" --expiry "$UTC_CUTOFF"
python3 "$reader/run_farm.py" "$P2_HOST" run "$P2_SOF" "$P2_FIXTURE" "$P2_STAGE" "$RESULT" "$LAB" \
  --seconds "$SECONDS_TO_TEST"
```

The joined image assembled at 13,543 ALMs, 195 M20Ks, and two DSPs. Bank A
setup passed at +0.147 ns. PCIe setup missed by 0.127 ns between configuration
validity and the H2C completion counters. The named readback path missed by
0.081 ns. The direct HIP audit found three additional input captures missing
by 0.044 ns or less. The farm materializer rejected this actual image before
creating an administrator stage. [Routed fit and named paths](../../../../benchmarks/hawkeye/hevc-av1-1080-native-joined-bar-read-fit.json)

The H2C follow-up isolates completion accounting from cross-producer TX arbitration. A second cut predecodes BAR read selects when the wrapper captures the address. Its directed check covers all 512 BAR words and preserves the existing read snapshot on a concurrent posted write. The joined recipe accepts both receipts when preparing a single profile for the native replay and routed audit. [H2C ownership and completion replay](h2c-count-directed.json) [BAR read predecode replay](h2c-bar-select-directed.json)

The joined timing follow-up matched all 24 outputs, both independent decoders, and every recorded transport timestamp. The 32 Hz model measured 32.011 fps with a 25.298 ms maximum, peak backlog one and zero deadline misses. A mismatched completion still entered quarantine. The module compiled on the farm. The exact 24-picture firmware passed all 19,200 scheduler mock releases and blocked nine injected faults. The joined profile needs a new fit. [Exact joined comparison](h2c-bar-followup-result.json) [Farm module and scheduler receipt](h2c-bar-followup-farm-build.json)

```sh
python3 "$reader/stage_joined.py" stage-h2c-followup "$P2_JOINED" \
  "$reader/h2c-count-directed.json" "$P2_FOLLOWUP" --bar-receipt "$reader/h2c-bar-select-directed.json"
python3 "$reader/stage_joined.py" fit-project "$P2_FOLLOWUP" "$WORKSPACE" "$P2_FOLLOWUP_FIT"
python3 "$reader/stage_joined.py" replay "$P2_FOLLOWUP" "$P2_FIXTURE" "$P2_FOLLOWUP_REPLAY" \
  --ffmpeg "$FFMPEG" --verilator "$VERILATOR"
python3 "$reader/stage_joined.py" host-build "$P2_FOLLOWUP_FIT" "$P2_FOLLOWUP_REPLAY" \
  "$P2_FIRMWARE" "$P2_FOLLOWUP_HOST" --h2c-bar-followup
```

Pass `h2c-bar-followup` as the final argument to `audit_read_stage.tcl` for this fit. The farm packager requires the two new predecode groups at all four corners in addition to the original audit and direct HIP check.
