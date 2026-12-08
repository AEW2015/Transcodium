# HawkEye HEVC-to-AV1 native PCIe replay

Each test builds the real board top against simulation models for the PCIe HIP, DDR, and PR-controller ports. Persona 2 sends 24 pictures through two host slots at 32 Hz and emits 1920 × 1080 AV1. Persona 11 sends 24 pictures through one host slot at 15 Hz and emits 3840 × 2160 AV1. Both testbenches check exact upload fencing, ordered output, the final C2H marker, and quarantine after an injected invalid PCIe completion. The shared scorer verifies the encoded capture, the decoded I420 hash from two independent decoders, all 72 transport timestamps, and the 50 ms deadline.

## Build and run

Use Python 3.11 or newer, Verilator with timing support, Make, a C++ toolchain, and FFmpeg with `libdav1d` and `libaom-av1`. Set `REPO` to the checkout, `ASSETS` to the checked external asset directory from the [Quartus preparation instructions](../../quartus/README.md), and `RUN` to a separate work directory. Use absolute paths and new output directories. The commands work from any working directory.

```sh
quartus="$REPO/loadouts/hawkeye/quartus"
tests="$REPO/loadouts/hawkeye/tests/hevc-native-replay"
python3 "$quartus/prepare.py" --profile hevc-av1-1080p-native-duplex "$ASSETS" "$RUN/p2-project"
python3 "$tests/replay.py" --profile 1080p run "$RUN/p2-project" "$RUN/p2-model"
python3 "$quartus/prepare.py" --profile hevc-av1-uhd-native-single "$ASSETS" "$RUN/p11-project"
python3 "$tests/replay.py" --profile uhd run "$RUN/p11-project" "$RUN/p11-model"
```

Pass `--ffmpeg "$FFMPEG"` before `run` or `--verilator "$VERILATOR"` after the project and output arguments to use alternate installations. The run checks the prepared profile's source and ROM hashes, compares the ordered HDL and macro assignments against the recipe, and checks the simulation support file hashes. The 24-picture simulations can take several minutes on the host, with UHD typically taking longer. Each writes `build.log`, `run.log`, `capture.obu`, and `result.json` under the output directory.

To replay the transmit and write-credit candidate, prepare `hevc-av1-1080p-native-tx-credits` and pass `--profile 1080p-tx-credits` before `run`. The original 1080p input, encoded and event oracles also apply to this candidate. [Transmit and write-credit candidate](../../quartus/hevc-av1-1080p-native-tx-credits/model-comparison.json)

The follow-up separates C2H descriptor clearing from lease retirement and validates the captured Bank A write address. Prepare `hevc-av1-1080p-native-lease-address` and select `--profile 1080p-lease-address` to run it against the same oracles. [Lease and address candidate](../../quartus/hevc-av1-1080p-native-lease-address/model-comparison.json)

V3 preserves the accepted H2C request length for Completion checks and isolates the wide PIO read reply data register. Prepare `hevc-av1-1080p-native-lease-address-v3` and select `--profile 1080p-lease-address-v3`. The 24 outputs and all upload, fence and acknowledgement timestamps match V2. [V3 model and cycle-equivalence receipt](../../quartus/hevc-av1-1080p-native-lease-address-v3/model-comparison.json)

V4 decouples the PCIe transmit packet data register from the shared issue enable and registers the Bank A read head metadata. Prepare `hevc-av1-1080p-native-lease-address-v4` and select `--profile 1080p-lease-address-v4`. The exact 24 outputs, stock decoder reconstructions, and all 72 native replay timestamps match V3. Routed setup missed by 0.247 ns on PCIe and 0.022 ns on Bank A. [V4 model and directed receipt](../../quartus/hevc-av1-1080p-native-lease-address-v4/model-comparison.json) · [V4 routed timing](../../../../benchmarks/hawkeye/hevc-av1-1080-native-lease-address-v4-fit.json)

V5 keeps shared PCIe link qualification out of packet data selection and captures the stable Bank A PIO request before the bridge grants it. Prepare `hevc-av1-1080p-native-lease-address-v5` and select `--profile 1080p-lease-address-v5`. The exact 24 outputs, stock decoder reconstructions, and all 72 native replay timestamps match V4. Routed Bank A setup passed at +0.143 ns. The PCIe receive and ready captures missed setup by up to 0.252 ns. [V5 model and directed receipt](../../quartus/hevc-av1-1080p-native-lease-address-v5/model-comparison.json) · [V5 routed timing and named audit](../../../../benchmarks/hawkeye/hevc-av1-1080-native-lease-address-v5-fit.json)

V6 keeps the V5 logic and adjusts only PCIe direct-capture placement and the build identity. Prepare `hevc-av1-1080p-native-lease-address-v6` and select `--profile 1080p-lease-address-v6` to use the same replay oracles. The placement audit checks all 37 canonical capture names, their fitted copies, the four RX-error outputs, and setup and hold at each operating corner. The original V6 Fitter stopped before routing. [Placement audit](../../quartus/hevc-av1-1080p-native-lease-address-v6/timing/README.md)

V6 recovery retains the 37 canonical sites and removes the three copy-family regions. Prepare `hevc-av1-1080p-native-lease-address-v6-no-alias-regions` and select `--profile 1080p-lease-address-v6-no-alias-regions` for the frozen replay. [Recovery timing audit](../../quartus/hevc-av1-1080p-native-lease-address-v6-no-alias-regions/timing/README.md)

The V6 baseline optimizer candidate retains the same capture sites and the four V5 optimizer overrides. Prepare `hevc-av1-1080p-native-lease-address-v6-baseline-optimizer` and select `--profile 1080p-lease-address-v6-baseline-optimizer` for the frozen replay. [Placement and donor audit](../../quartus/hevc-av1-1080p-native-lease-address-v6-baseline-optimizer/timing/README.md)

The V6 residual PCIe candidate adds seven measured direct-capture sites. Prepare `hevc-av1-1080p-native-lease-address-v6-residual-pcie` and select `--profile 1080p-lease-address-v6-residual-pcie` for the frozen replay. [Placement and donor audit](../../quartus/hevc-av1-1080p-native-lease-address-v6-residual-pcie/timing/README.md)

The P2 AW and link admission candidate preserves the 24-picture native trace, both decoder checks and all 72 events. Select `--profile 1080p-lease-address-v6-aw-link` for the full replay. [Directed checks](../../quartus/hevc-av1-1080p-native-lease-address-v6-aw-link/directed/README.md)

From a fitted V5 project, reproduce the named link, transmit and PIO queries at the four TimeQuest corners. Check the global setup and hold reports as well.

```sh
quartus_sta -t "$REPO/loadouts/hawkeye/tests/hevc-native-replay/audit_named_corners.tcl" \
  hawkeye_prores_av1_fit "$RUN/v5-named-timing"
```

Run the focused link, retirement, and PIO checks with Icarus Verilog. They resolve all simulation sources from the pinned public recipes.

```sh
python3 "$tests/directed/directed.py" "$RUN/p2-v5-directed"
```

To verify an existing model capture and transcript:

```sh
python3 "$tests/replay.py" --profile 1080p score "$RUN/p2-model/run.log" "$RUN/p2-model/capture.obu"
python3 "$tests/replay.py" --profile uhd score "$RUN/p11-model/run.log" "$RUN/p11-model/capture.obu"
```

Both fixtures use the same eight closed GOPs of restricted synthetic HEVC. The first picture of each group supplies a random-access point. Each manifest pins its input files, geometry-specific AV1 oracles, and concatenated stock-decoder image hash. The testbenches check all expected output bytes before reporting completion. The PCIe, DDR, and PR port models exercise RTL protocol behavior. Routed timing and physical throughput are measured separately. [1080p model receipt](../../quartus/hevc-av1-1080p-native-duplex/model-comparison.json) · [UHD model receipt](../../quartus/hevc-av1-uhd-native-single/model-comparison.json)

The residual placement candidate uses `--profile 1080p-lease-address-v6-aw-link-residual-placement`. It uses measured alternate sites for seven direct HIP captures, moves RX8, and constrains two completion registers. The archived 24-picture replay was re-scored against the unchanged functional RTL. The new placement still requires a routed fit. [Donor evidence](../../quartus/hevc-av1-1080p-native-lease-address-v6-aw-link-residual-placement/placement-evidence.json)

The two-site P2 candidate uses `--profile 1080p-lease-address-v6-aw-link-residual-placement-rx29-valid`. It moves the HIP receive-valid capture and constrains completion data bit 4 using measured same-route placements. The 24-picture archive applies to the unchanged functional RTL. The new placement still requires a routed fit. [Donor evidence](../../quartus/hevc-av1-1080p-native-lease-address-v6-aw-link-residual-placement-rx29-valid/placement-evidence.json)
