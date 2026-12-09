# P1 staged EMIF write verification

The P1 V6 fit missed Bank A setup by 0.683 ns from `return_valid` to `verify_head`. The prototype registers the classified verification valid and its matching data before advancing the readback pointer in interleaved mode. The ordinary AXI read path keeps its existing return stage. [Routed control fit](../../../../../benchmarks/hawkeye/prores-av1-1080-native-write-range-v6-fit.json)

Run both versions from the repository root with Python 3.11, Verilator, Make, and a C++ compiler. Use a new directory for `WORK`. The runner resolves the original batch adapter and EMIF dependencies from the checked P1 V6 manifest. It applies the readback change and extends the existing EMIF regression in the scratch directory. The test uses modeled DDR responses and needs no camera media, Quartus, or board access.

```sh
python3 loadouts/hawkeye/tests/prores-lt-functional/p1-readback/run.py "$WORK"
```

Use `--verilator /path/to/verilator` to select an executable outside `PATH`. Both versions accepted eight verification returns on consecutive clocks and associated four injected errors with the correct write IDs. All four 256-bit and 512-bit separated and interleaved configurations preserved ordered AXI read and write responses. The separated traces matched cycle for cycle. Interleaved verification took five clocks from the last native readback to the first write completion, compared with four clocks in the control. The prototype needs a new fit to measure timing, and the independent AW admission and PCIe timing paths remain open. [Comparison receipt](comparison.json)

## Original-camera board-top replay and fit deck

Prepare the V6 control project and the six original camera packets and comparison streams using the [native board-top commands](../README.md#native-board-top-model). Set `CONTROL` to the prepared P1 control and `MOUNTED_WORKSPACE` to the host root mounted at `/workspace` in the Quartus container. Set `CANDIDATE` under that root and choose a fresh `REPLAY` directory. The staging script checks the baseline source hashes, writes separate host and container projects with the same RTL, and records a new build identity. It retains the V6 board constraints and PCIe placement assignments.

```sh
tools=loadouts/hawkeye/tests/prores-lt-functional
python3 "$tools/qualify_timing_candidate.py" p1 stage "$CONTROL" "$CANDIDATE" "$MOUNTED_WORKSPACE"
python3 "$tools/qualify_timing_candidate.py" p1 replay "$CONTROL" "$CANDIDATE/model-project" \
  "$ORACLE" "$ORACLE" "$REPLAY" --ffmpeg "$FFMPEG"
```

The candidate model delivered six original pictures at **31.986 fps** with a **28.521 ms** maximum host latency and zero 50 ms deadline misses. All encoded bytes and both independent decoders matched the V6 reference. The restricted P1 encoder is the same codec used in the V6 functional replay. [Board-top receipt](native-replay.json)

In the licensed Quartus 26.3 container, run `quartus_sh --flow compile hawkeye_prores_av1_fit -c hawkeye_prores_av1_fit` from the staged `fit-project`. Use the image for the [physical smoke](../README.md#three-second-native-dma-smoke) after the exact image passes routed timing and the named Bank A and PCIe checks. Pair that image with the corresponding camera firmware and farm grant.

The seed 3 image fit and assembled. The 125 MHz codec clock passed setup at +0.226 ns. The named readback pointer and compare groups passed, and the worst overall setup slack was −0.232 ns on the Bank A AW duplicate-address comparator and −0.049 ns on direct PCIe HIP capture. Hold, recovery, removal, and minimum pulse width all passed. [Routed fit and four-corner results](../../../../../benchmarks/hawkeye/blackmagic-lt-p1-readback-fit.json)

Use `--seed 2 --fit-threads 2` on the staging command for the placement trial. Its identity binds the selected Quartus settings, the verified RTL, and the clock constraints.

## Registered AW comparison

The follow-up captures AW before the registered duplicate-address comparisons. A pending AW can survive retirement of a previous same-address write. The directed test checks 256-bit and 512-bit bridges in both arbitration modes. It also withholds W until the earlier write retires and checks response values and order and the readback completion interval. [AW comparison receipt](aw-match-model.json)

The routed AW candidate reduced the Bank A setup miss to 0.107 ns and the worst remaining Bank A path crosses the AXI B response into DMA write retirement. PCIe setup missed by 0.386 ns through the link qualification, transmit arbiter and scatter-gather issue path. Of the direct HIP capture endpoints, `rx_eop_q` missed by 0.024 ns. The next transport retime must preserve issue suppression on reset and link loss and keep in-flight B responses ordered through retirement. [Four-corner timing and named checks](../../../../../benchmarks/hawkeye/blackmagic-lt-p1-aw-hip-fit.json)

```sh
python3 "$tools/p1-readback/run_aw_match.py" "$CANDIDATE/model-project" "$AW_REPLAY"
```

Stage the registered comparator and its PCIe capture placements together from the checked P1 V6 control. The fit deck gives `rx_valid_q` and `rx_eop_q` the sites measured in the common PR V20 R3 design and enables periphery-to-core optimization for both registers and `rx_sample[34]` and `rx_sample[71]`. The exact project keeps the audited `rx_error_q` site at `FF_X21_Y36_N20`. Recheck its direct HIP setup and hold along with the newly assigned captures.

```sh
python3 "$tools/qualify_timing_candidate.py" p1 stage \
  "$CONTROL" "$AW_CANDIDATE" "$MOUNTED_WORKSPACE" --aw-match-hip
python3 "$tools/qualify_timing_candidate.py" p1 replay "$CONTROL" "$AW_CANDIDATE/fit-project" \
  "$ORACLE" "$ORACLE" "$AW_BOARD_REPLAY" --ffmpeg "$FFMPEG" --jobs 2
```

The exact staged design replayed six original camera packets at **31.987 fps**, with a **28.798 ms** maximum simulated host latency and zero 50 ms deadline misses. The six encoded outputs and both independent decoder reconstructions matched the control. [Board-top receipt](aw-match-native-replay.json)

## Transmit priority and registered write responses

The transport change reuses the P2 transmit arbiter. It selects packet ownership from offer signals that omit the common link qualifier and still checks the current link, readiness, configuration and requester before a transfer. The P1 legacy mailbox keeps its separate BAR data registers. The optional Bank A change loads the first write response as the verification fence retires, then loads each next response on acceptance. IDs and status hold until accepted, and the directed comparison shows no added response cycles. [Transmit comparison](tx-priority-model.json) · [Bank A comparison](b-response-model.json) · [Transmit-only original-camera replay](tx-priority-native-replay.json)

The combined candidate delivered six original pictures with byte-exact AV1 at **31.987 modeled fps** and a **28.798 ms** maximum latency, with zero 50 ms misses. Both independent decoders matched. The full Arria 10 fit uses this exact revision. [Combined native replay](tx-b-native-replay.json)

Use `CONTROL` and `MOUNTED_WORKSPACE` from the earlier staging commands. Use `AW_CANDIDATE` from the registered AW comparison and choose fresh output directories for the combined candidate and both regressions. The PCIe comparison uses Icarus Verilog, and the EMIF comparison uses Verilator.

```sh
python3 "$tools/p1-readback/stage_tx_priority.py" \
  "$CONTROL" "$TX_B_CANDIDATE" "$MOUNTED_WORKSPACE" --register-b
python3 "$tools/p1-readback/run_tx_priority.py" "$AW_CANDIDATE/model-project" \
  "$TX_B_CANDIDATE/model-project" "$TX_COMPARISON"
python3 "$tools/p1-readback/run_b_response.py" "$AW_CANDIDATE/model-project" \
  "$TX_B_CANDIDATE/model-project" "$B_COMPARISON"
python3 "$tools/qualify_timing_candidate.py" p1 replay "$CONTROL" "$TX_B_CANDIDATE/model-project" \
  "$ORACLE" "$ORACLE" "$TX_B_REPLAY" --ffmpeg "$FFMPEG"
```

After the fit, run both named audits from the candidate's `fit-project`. Set `HAWKEYE_TESTS` to `loadouts/hawkeye/tests`, `QUARTUS_RECIPES` to `loadouts/hawkeye/quartus`, and `AUDIT` to a fresh output directory. Use absolute paths visible to Quartus.

```sh
quartus_sta -t "$HAWKEYE_TESTS/p1-native-replay/audit_p1_bar_write_id.tcl" \
  hawkeye_prores_av1_fit "$AUDIT/bank-a" readback-stage
quartus_sta -t "$QUARTUS_RECIPES/prores-av1-1080p-native-readback-verify-v4/timing/audit_p1_v4_hip.tcl" \
  hawkeye_prores_av1_fit "$HAWKEYE_TESTS/prores-lt-functional/p1-readback/tx-b-hip-settings.tsv" "$AUDIT/hip" 7
```

For a paired profile with sealed HIP retune targets, use `audit_timing.py p1` so the checked fit QSF supplies those targets alongside fixed sites. The audit reports each fitted capture and replica at all four setup and hold corners. The whole HIP failure census still includes generated endpoints that are outside the selected fabric captures.

## Registered BAR request and Bank A duplicate decision

The TX and B-response fit moved the worst PCIe path to `rx_sample[67]` through the BAR data mux to the completion register. Bank A had two misses of 0.016 ns from the AW compare into the write pool. [Routed TX and B-response report](../../../../../benchmarks/hawkeye/blackmagic-lt-p1-tx-b-fit.json)

Register the BAR read, write, address, payload and requester fields together. The new stage preserves read-after-write order, and the directed test verifies that link loss and configuration loss suppress pending writes. The separate Bank A change registers the duplicate decision before wide pool admission; both results preserve the old readback and ordered response behavior. [BAR comparison](bar-stage-comparison.json) · [Bank A duplicate comparison](registered-duplicate-comparison.json)

```sh
python3 "$tools/p1-readback/stage_tx_priority.py" "$CONTROL" "$BAR_AW_CANDIDATE" "$MOUNTED_WORKSPACE" \
  --register-b --register-bar --register-duplicate
python3 "$tools/p1-readback/run_bar_stage.py" "$BAR_AW_CANDIDATE/model-project" "$BAR_COMPARISON"
python3 "$tools/p1-readback/stage_duplicate_match.py" "$TX_B_CANDIDATE/model-project" "$DUPLICATE_COMPARISON"
python3 "$tools/qualify_timing_candidate.py" p1 replay "$CONTROL" "$BAR_AW_CANDIDATE/model-project" \
  "$ORACLE" "$ORACLE" "$BAR_AW_REPLAY" --ffmpeg "$FFMPEG"
```

The staged combined revision matched all six reference outputs with both AV1 decoders at **31.986 modeled fps**. Worst release-to-host latency was **29.001 ms**, with zero 50 ms misses. The exact revision is in the Arria 10 full fit. [Combined native replay](bar-duplicate-native-replay.json)

The combined BAR and duplicate-check fit passed all seven named Bank A and BAR setup and hold groups. Global setup still missed 0.284 ns from the Bank A EMIF reset anchor to the native command buffer and 0.246 ns from the PCIe hard block launch into `currentspeed_r[1]`. The 125 MHz codec passed at +0.147 ns. The independent PCIe audit includes all seven bound application capture sites and the direct HIP failures. The fitted image has no physical run. [Combined routed timing](../../../../../benchmarks/hawkeye/blackmagic-lt-p1-bar-duplicate-fit.json)

## Local Bank A command queue reset

The local queue reset asserts immediately and releases after two Bank A rising edges. Queue ready and valid stay low during reset release. The directed test extracts the actual queue wiring from the staged EMIF source. Both variants flush two stalled commands before the next clock and transmit the same three checked read and write commands. The candidate uses the combined BAR and duplicate-check deck's original timing constraints. [Warm reset comparison](command-reset-comparison.json)

The reset-only board-top model matched all six AV1 outputs and both stock decoders at **31.986 fps**, with **29.001 ms** maximum modeled latency and zero 50 ms misses. The Bank A command release register was present in the generated model. [Reset-only board-top replay](command-reset-native-replay.json) [Model elaboration](command-reset-active-model.json)

The reported setup path also crosses `a_memory_ready` before the command queue's push enable. The follow-up uses local reset release for the command bridge's calibration gate and the queue's downstream ready gate. Its six-picture model matched every release and completion timestamp from the BAR and duplicate-check control, plus the exact encoded bytes and both independent decodes. Add `--local-calibration` to both `compare` and `stage` and choose fresh output directories for that variant. [Local calibration comparison](command-calibration-comparison.json) [Board-top replay](command-calibration-native-replay.json) [Model elaboration](command-calibration-active-model.json)

The full Arria 10 fit of the local-calibration variant passed Bank A user-clock setup at +0.029 ns and codec setup at +0.053 ns. All seven named BAR and Bank A groups passed setup and hold at all four corners. Two setup paths still block programming. The EMIF reset anchor to its internal PHY control register missed by 0.249 ns, and the PCIe HIP launch to `rx_sample[102]` missed by 0.026 ns. [Routed timing receipt](../../../../../benchmarks/hawkeye/blackmagic-lt-p1-local-calibration-fit.json)

```sh
python3 "$tools/p1-readback/stage_command_reset.py" compare \
  "$BAR_AW_CANDIDATE/model-project" "$RESET_DIRECTED" --verilator "$VERILATOR"
python3 "$tools/p1-readback/stage_command_reset.py" stage "$BAR_AW_CANDIDATE" "$RESET_CANDIDATE"
python3 "$tools/qualify_timing_candidate.py" p1 replay "$CONTROL" "$RESET_CANDIDATE/model-project" \
  "$ORACLE" "$ORACLE" "$RESET_CANDIDATE/board-top-replay" --verilator "$VERILATOR" --ffmpeg "$FFMPEG"
python3 "$tools/p1-readback/stage_command_reset.py" verify-model "$RESET_CANDIDATE" "$RESET_MODEL_PROOF"
```

## Local calibration placement experiment

The seed-3 fit has one failing endpoint on each of the two setup paths. At the 100 °C slow corner, the Bank A reset anchor at `FF_X41_Y46_N52` drives the internal PHY register at `TILECTRL_X78_Y114_N2` with 5.133 ns of data delay and −0.249 ns slack. At the 0 °C slow corner, the direct PCIe hard-block route into `rx_sample[102]` has 1.540 ns of interconnect delay and −0.026 ns slack. The Fitter chose site `FF_X17_Y22_N26` for that capture. The existing QSF preserves its explicit locations for nearby capture registers. [Seed-3 fit](../../../../../benchmarks/hawkeye/blackmagic-lt-p1-local-calibration-fit.json)

Try seed 2 on this exact calibration deck. An earlier P1 revision reached +0.336 ns worst setup slack on the Bank A PHY clock with that seed. The stager changes one fit QSF line and writes the control and candidate hashes to `placement.json`. The source-defined runtime base ID is still `2eb0e7ac2fe2`. The original model project, Blackmagic test firmware, and generated host inputs matched byte-for-byte in both preparations. Each fitted image gets a separate SOF hash and fresh timing receipts for the farm campaign. [Earlier seed-2 fit](../../../../../benchmarks/hawkeye/blackmagic-lt-p1-readback-seed2-fit.json)

```sh
python3 "$tools/p1-readback/stage_placement.py" "$CALIBRATION_CANDIDATE" "$PLACEMENT_CANDIDATE" --seed 2
```

Run the [global and named timing audits](../farm-campaign.md#prepare-the-exact-native-host) on the candidate built with Quartus 26.3. Compare Bank A PHY, Bank A user, PCIe, and codec setup slack across all four corners against seed 3. The supplementary audit reports setup and hold for the two original launch and capture pairs even when another path becomes critical. Run it from each corresponding fit directory with new output paths.

```sh
quartus_sta -t "$AUDIT_DIR/audit_placement.tcl" hawkeye_prores_av1_fit "$SEED3_PATHS"
quartus_sta -t "$AUDIT_DIR/audit_placement.tcl" hawkeye_prores_av1_fit "$SEED2_PATHS"
```

## RUN book prefix decode

Seed 2 closed the EMIF PHY and PCIe setup paths at +0.292 ns and +0.016 ns and Bank A user setup at +0.077 ns. The remaining worst setup path was −0.101 ns in the 125 MHz ProRes decoder. Reservoir bits feed prefix and length calculation, a variable shift, full symbol reconstruction, and the next RUN book. The source candidate selects the next RUN book directly from the leading nine bits. A fixed-slice case preserves the original wrapped over-wide EXP2 token before the existing error check rejects it.

The classification comparison covered 884,730 normally sized and 262,144 over-wide codewords across the six reachable RUN books. The streamed RTL comparison used 145 valid and malformed inputs, with 555 matching coefficients and 2,961 matching interface cycles. The candidate retains the seed-2 placement settings and adds no cycle to the decode. [Seed-2 routed timing](../../../../../benchmarks/hawkeye/blackmagic-lt-p1-calibration-seed2-fit.json) [RUN comparison](run-prefix-comparison.json)

The `b665` board-top model matched the six original Blackmagic AV1 outputs, both independent decoder hashes, and every release and completion timestamp from the calibration design. It delivered **31.986 modeled fps**, with **29.001 ms** maximum latency and zero 50 ms misses. [Candidate replay](run-prefix-native-replay.json)

The fitted `b665` image passes the constrained global and named timing checks. Worst setup is +0.039 ns on Bank A, with +0.063 ns on the PCIe HIP, +0.337 ns on the codec clock, and +0.366 ns on the EMIF PHY. Overall hold is +0.014 ns. The direct two-worker reservoir-to-RUN-book audit reports at least +2.549 ns setup and +0.158 ns hold. Quartus still lists the asynchronous `pcie_perst` input as partially constrained. The image uses 69,714 ALMs, 229 RAM blocks and 129 DSP blocks. [Routed timing](../../../../../benchmarks/hawkeye/blackmagic-lt-p1-run-prefix-fit.json) [Named paths](run-prefix-bound-audit.json) [RUN-book paths](run-prefix-paths.tsv)

```sh
python3 "$tools/p1-readback/stage_run_prefix.py" compare "$SEED2_CANDIDATE/model-project" \
  "$RUN_PREFIX_DIRECTED" --verilator "$VERILATOR"
python3 "$tools/p1-readback/stage_run_prefix.py" stage "$SEED2_CANDIDATE" "$RUN_PREFIX_CANDIDATE"
python3 "$tools/qualify_timing_candidate.py" p1 replay "$CONTROL" "$RUN_PREFIX_CANDIDATE/model-project" \
  "$ORACLE" "$ORACLE" "$RUN_PREFIX_CANDIDATE/board-top-replay" --jobs 1 --verilator "$VERILATOR" --ffmpeg "$FFMPEG"
```

Run the focused TimeQuest audit from the seed-2 control and RUN candidate fit directories with separate outputs. It binds worker 0 and worker 1 separately and records the worst reservoir-to-RUN-codebook setup and hold path at each of the four corners, including endpoints, slack, data delay, and logic depth. Compare it alongside the standard routed and named timing verdicts.

```sh
quartus_sta -t "$AUDIT_DIR/audit_run_prefix.tcl" hawkeye_prores_av1_fit "$SEED2_RUN_PATHS"
quartus_sta -t "$AUDIT_DIR/audit_run_prefix.tcl" hawkeye_prores_av1_fit "$CANDIDATE_RUN_PATHS"
```

Seed 2 passed the two original setup paths at +0.292 ns for the EMIF PHY reset and +0.741 ns for the direct `rx_sample[102]` capture. The global PCIe HIP clock passed at +0.016 ns, Bank A user setup passed at +0.077 ns and the complete named audit passed. The only remaining violating clock is 125 MHz codec setup, with −0.101 ns from the ProRes entropy reservoir to the RUN codebook. [Seed-2 timing receipt](../../../../../benchmarks/hawkeye/blackmagic-lt-p1-calibration-seed2-fit.json)
