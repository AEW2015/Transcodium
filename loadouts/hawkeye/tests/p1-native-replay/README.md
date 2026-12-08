# HawkEye P1 native ProRes-to-AV1 replay

This replay exercises the exact `2081e0f7…` board-top source with simulated PCIe and DDR endpoints. It runs four repeats of a six-picture high-detail ProRes group through both host slots at an absolute 40 Hz release cadence. The testbench follows the fixed host scheduler's descriptor-offer ordering and checks output leases and malformed PCIe completion quarantine. The scorer checks encoded bytes, all 72 upload/fence/acknowledgement timestamps, and the two independent AV1 decoders.

Supply the six `frame-0.prores` through `frame-5.prores` packets and the six corresponding `frame-N.obu` oracles in a separate directory. The [fixture manifest](fixture-manifest.json) pins their sizes and SHA-256. The runner verifies those bytes before compiling and constructs the full 24-picture model fixture from the six pairs.

## Build and run

Use Python 3.11 or newer, Verilator with timing support, Make, a C++ toolchain, and FFmpeg with the `libdav1d` and `libaom-av1` decoders. This test shares simulation support with the [HEVC native replay](../hevc-native-replay/README.md). Set `REPO` to the checkout, `ASSETS` to the checked external asset directory from the [Quartus preparation instructions](../../quartus/README.md), `FIXTURE` to the external six-picture directory, and `RUN` to a working directory. Use absolute paths and new output subdirectories.

```sh
tests="$REPO/loadouts/hawkeye/tests/p1-native-replay"
quartus="$REPO/loadouts/hawkeye/quartus"
python3 "$quartus/prepare.py" --profile prores-av1-1080p-native-pio-offer "$ASSETS" "$RUN/p1-project"
python3 "$tests/run.py" --fixture "$FIXTURE" run "$RUN/p1-project" "$RUN/p1-model"
```

Use `lint` in place of `run` to check the prepared source and board-top model elaboration. Pass `--ffmpeg "$FFMPEG"` before the subcommand or `--verilator "$VERILATOR"` after the project and output arguments to select tools outside PATH. A full replay writes `build.log`, `run.log`, `capture.obu`, and `result.json`. To check an existing capture and transcript:

```sh
python3 "$tests/run.py" --fixture "$FIXTURE" score "$RUN/p1-model/run.log" "$RUN/p1-model/capture.obu"
```

For the registered read-head candidate, prepare `prores-av1-1080p-native-read-head` and pass `--profile read-head` before `run` or `lint`. The input pairs and exact timestamp oracle are shared with the PIO-offer replay. [Read-head candidate](../../quartus/prores-av1-1080p-native-read-head/model-comparison.json)

For the V2 follow-up, prepare `prores-av1-1080p-native-link-pio-v2` and pass `--profile link-pio-v2` before `run` or `lint`. It reuses the same pinned 40 Hz fixture, encoded and decoded oracles, and 72 event timestamps. [V2 model receipt](../../quartus/prores-av1-1080p-native-link-pio-v2/model-comparison.json)

Prepare `prores-av1-1080p-native-bar-write-id-v3` and select `--profile bar-write-id-v3` to replay the split BAR completion path and Bank A write-ID capture. All 24 encoded outputs, both decoder hashes and all 72 model timestamps matched V2. [V3 model receipt](../../quartus/prores-av1-1080p-native-bar-write-id-v3/model-comparison.json) · [BAR completion test](../p1-bar-completion/README.md)

Prepare `prores-av1-1080p-native-readback-verify-v4` and select `--profile readback-verify-v4` to replay the separated DDR readback comparison. V4 matches the V3 oracle and all 72 timestamps. Run `run_unit_models.py` with `--assets` to compare 910 cycles of the 256-bit and 512-bit DDR interfaces, including readback corruption, overlap and backpressure. The board-top model exercised the new readback logic. The sealed fit source adds four PCIe placements and its own build identity. [V4 model receipt](../../quartus/prores-av1-1080p-native-readback-verify-v4/model-comparison.json) · [V4 placement evidence](../../quartus/prores-av1-1080p-native-readback-verify-v4/placement-proposal.json)

The routed V4 audit verified the removal of the old return-valid path and measured +0.011 ns on the Bank A readback comparison. It also bound the four proposed PCIe sites. [V4 timing and checks](../../quartus/prores-av1-1080p-native-readback-verify-v4/timing/README.md)

Prepare `prores-av1-1080p-native-write-admission-v5` and select `--profile write-admission-v5` for the new AW capture, LEVEL lookup and PCIe link placement. The full replay matched the V4 stream and 72 timestamps. The directed regression compares both DDR widths and arbitration modes, and tests the LEVEL lookup against the exact V4 decoder.

```sh
python3 "$REPO/loadouts/hawkeye/tests/p1-native-replay/level_only.py" \
  "$V4/codec-rtl/prores_coefficients.sv" "$V5/codec-rtl/prores_coefficients.sv"
```

The [V5 model receipt](../../quartus/prores-av1-1080p-native-write-admission-v5/model-comparison.json) records the transport results. The [LEVEL test receipt](../../quartus/prores-av1-1080p-native-write-admission-v5/level-proof.json) and [link-site measurements](../../quartus/prores-av1-1080p-native-write-admission-v5/link-placement-witnesses.json) identify the tested logic and donor fit.

Prepare `prores-av1-1080p-native-write-range-v6` and select `--profile write-range-v6` to test write range validation after address capture. The optional unit suite compares V6 against the previous 910-cycle DDR interface trace. Its 24-picture replay matched V5 on encoded output, reconstruction and all 72 timestamps. [V6 model receipt](../../quartus/prores-av1-1080p-native-write-range-v6/model-comparison.json)

V3 passed the named BAR completion and Bank A write-ID timing checks. The worst Bank A setup path missed by 0.505 ns in readback verification, and PCIe receive capture missed by 0.215 ns. Run the named audit from the fitted project to examine these scopes separately. [V3 routed timing](../../../../benchmarks/hawkeye/prores-av1-1080-native-bar-write-id-v3-fit.json)

```sh
quartus_sta -t "$REPO/loadouts/hawkeye/tests/p1-native-replay/audit_p1_bar_write_id.tcl" \
  hawkeye_prores_av1_fit "$RUN/p1-v3-named-timing"
```

The model delivered 39.733 fps from first to last acknowledgement and 39.920 fps between equivalent positions in successive groups. Worst release-to-host latency was 41.360 ms. All 24 pictures exceeded 25 ms and met the separate 50 ms budget. These are model measurements. [Archived model receipt](../../../../benchmarks/hawkeye/prores-av1-1080-native-pio-offer-rtl.json) · [Routed timing receipt](../../../../benchmarks/hawkeye/prores-av1-1080-native-pio-offer-fit.json)
