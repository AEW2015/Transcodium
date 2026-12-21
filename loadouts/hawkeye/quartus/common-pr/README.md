# HawkEye Common PR source recipes

These source profiles target HawkEye PCB 5B23 with Arria 10 FPGA `10AX048E4F29E3SG`. Use Quartus Prime Pro 26.3 build 114 with Arria 10 device support. The materializer verifies the exact authored inputs and external IP entry points. It keeps the assignment order of every preserved Quartus revision while relocating file operands.

| Profile | Lab base ID | Available revisions |
| --- | --- | --- |
| `v13` | `5a4bdc21d166e7e6eabab304caf6448bb1f6122a53ed8854923362b0e146abba` | Static base, 1080p ProRes → AV1, 1080p HEVC → AV1, 1440p HEVC → AV1 |
| `v14` | `c81e51db9401235ad5ed1b8efae34c5692a498f760d4e865423575ce754ca2e9` | Static base, 1080p ProRes → AV1, 1080p HEVC → AV1, optional 1440p HEVC → AV1 |
| `v15` | `61b668334ed35f969cef14a964fca526f93fd6fc083640f8c55227bef76f8c5d` | Static base, 1080p ProRes → AV1, 1080p HEVC → AV1, optional 1440p HEVC → AV1 |
| `v16` | `6d3e605b198321ac91712725de4fa5a823bc60c9ebb159c569108a16976ab135` | Static base, 1080p ProRes → AV1, 1080p HEVC → AV1, optional 1440p HEVC → AV1 |
| `v17` | `93e359295686649845de5913cd1344df28aaf1943531d33e6d0e0b670abcb30d` | Static base, 1080p ProRes → AV1, 1080p HEVC → AV1, optional 1440p HEVC → AV1 |
| `v18` | `61e79573752e5a977309e9095f0ab61357a49779a52b9ac509d28d2d81d93b73` | Static base, 1080p ProRes → AV1, 1080p HEVC → AV1, optional 1440p HEVC → AV1 |
| `v19` | `152274a0cf28238b2e60ee70a62c9dc3aea4aacefd046ee86d838989513686c1` | Static base, 1080p ProRes → AV1, 1080p HEVC → AV1, optional 1440p HEVC → AV1 |
| `v20` | `0523c1e6e6525c8cb3cd1341d70d872d705f20baf93264026e8dc91afb1c3b7c` | Static base, 1080p ProRes → AV1, 1080p HEVC → AV1, optional 1440p HEVC → AV1 |
| `v20-r2` | `26152833f258dbe74afbc19208bc5d4e812deef51815dad3b4dcfb9ec5db1516` | Static base, 1080p ProRes → AV1, 1080p HEVC → AV1, optional 1440p HEVC → AV1 |
| `v20-r3` | `99ba55b99dc574cb0f3c1be0fd06de7151e93b24698be064c8d72e22d8299ee1` | Static base, 1080p ProRes → AV1, 1080p HEVC → AV1, optional 1440p HEVC → AV1 |
| `v20-r4` | `a69d216d1702235c02a61cc54326d3eeb681fd94b17be1fa5c9cd1483410c973` | Static base, 1080p ProRes → AV1, 1080p HEVC → AV1, optional 1440p HEVC → AV1 |
| `v20-r5` | `64829d491b9ee97c13d1db75246f5ee6e6de876a98d5784303b68e95ce9f2ce7` | Static base, 1080p ProRes → AV1, 1080p HEVC → AV1, optional 1440p HEVC → AV1 |

The Quartus revisions are `hawkeye_prores_av1_fit`, `prores_av1_impl`, `hevc_av1_impl` and `hevc_av1_1440_impl`. V13 registers all four. The default V14 through V20 projects register the static base and both 1080p implementations. `--geometry-1440` adds the matching 1440p implementation. All seven optional 1440p implementations have been materialized and linted. The V15 base assembled with −0.225 ns worst setup slack. The V16 source stages the Bank A raster token and moves PCIe captures at bits 145 and 154. The V17 source narrows ProRes LEVEL feedback and places eleven PCIe RX capture registers. The V18 source updates four PCIe capture positions and preserves the V17 data path and SDC. V19 isolates the Bank A PIO read payload register from host admission and updates four PCIe captures. V20 updates seven PCIe capture locations and preserves the V19 Bank A reply logic and timing constraints. A timing-qualified base and its newly exported static QDB and masks are required before assembling matched partial images. [V13 fit receipt](../../../../benchmarks/hawkeye/pr-common-v13-fit.json) · [V14 fit receipt](../../../../benchmarks/hawkeye/pr-common-v14-fit.json) · [V15 fit receipt](../../../../benchmarks/hawkeye/pr-common-v15-fit.json) · [V16 source audit](../../../../benchmarks/hawkeye/pr-common-v16-source-audit.json)

The four V18 placements and all 37 PR request paths passed their named audits. The base assembled, and the Bank A host response and PCIe receive paths remain open for setup timing. Use the fit receipt to verify the archived base, SOF, static QDB and masks. [V18 fit receipt](../../../../benchmarks/hawkeye/pr-common-v18-fit.json)

## Generate the checked Quartus inputs

Follow the [flat project asset recipe](../README.md) for the seven board QIPs and the two Quartus support Verilog files. The same exact file digests appear in [the Common PR manifest](manifest.json). Keep each generated QIP in its complete generated tree. Use symlinks to supply each named entry from the external assets directory.

Generate the exact-device internal host PR controller and the separate 62.5 MHz PR clock PLL with the included script. Activate Arria 10 support through your usual Quartus license setup.

```sh
bash generate_pr_ip.sh "$PR_IP_BUILD"
bash generate_pr_ip.sh "$PR_CLOCK_BUILD" --clock-only
ln -s "$PR_IP_BUILD/hawkeye_pr_ip/hawkeye_pr_ip.qip" "$ASSETS/hawkeye_pr_ip.qip"
ln -s "$PR_CLOCK_BUILD/hawkeye_pr_iopll/hawkeye_pr_iopll.qip" "$ASSETS/hawkeye_pr_iopll.qip"
```

Use absolute paths for the two symlink targets. The script generates the controller and PLL from tracked IP parameters. Generated IP internals, Quartus databases, bitstreams and license files stay in the local output and tool directories.

## Materialize a source project

Run these commands from this directory. Use a separate new output directory per profile.

```sh
python3 prepare.py v13 "$ASSETS" "$V13_BUILD"
python3 prepare.py v14 "$ASSETS" "$V14_BUILD"
python3 prepare.py v14 "$ASSETS" "$V14_P10_BUILD" --geometry-1440
python3 prepare.py v15 "$ASSETS" "$V15_BUILD"
python3 prepare.py v15 "$ASSETS" "$V15_P10_BUILD" --geometry-1440
python3 prepare.py v16 "$ASSETS" "$V16_BUILD"
python3 prepare.py v16 "$ASSETS" "$V16_P10_BUILD" --geometry-1440
python3 prepare.py v17 "$ASSETS" "$V17_BUILD"
python3 prepare.py v17 "$ASSETS" "$V17_P10_BUILD" --geometry-1440
python3 prepare.py v18 "$ASSETS" "$V18_BUILD"
python3 prepare.py v18 "$ASSETS" "$V18_P10_BUILD" --geometry-1440
python3 prepare.py v19 "$ASSETS" "$V19_BUILD"
python3 prepare.py v19 "$ASSETS" "$V19_P10_BUILD" --geometry-1440
python3 prepare.py v20 "$ASSETS" "$V20_BUILD"
python3 prepare.py v20 "$ASSETS" "$V20_P10_BUILD" --geometry-1440
python3 prepare.py v20-r2 "$ASSETS" "$V20_R2_BUILD"
python3 prepare.py v20-r2 "$ASSETS" "$V20_R2_P10_BUILD" --geometry-1440
```

The manifest also pins Verilog includes and the 1440p coefficient ROM. `prepare.py` validates those dependencies and records both the archived and relocated QSF hashes in `preparation.json`. The generated QSFs retain the exact source ordering, project revision type, locations and clock constraints. The implementation QSFs name `pr_static.qdb` at the project root. Select the base revision first when building from this source package. The optional V14 through V20 implementations preserve the codec partition ports and advertise persona 10 for 2560×1440 HEVC to AV1. Its output address is `0x00b40000` and its input limit is 65,536 bytes per access unit. Each partial implementation requires the static QDB and assembly masks from its own timing-qualified base. Run `python3 tests/check_geometry_profile.py "$ASSETS" --profile v20` to test the V20 materialization. [Portable source validation](source-validation.json)

## Run the SG differential test

Use Python 3.11 or later and Icarus Verilog with `iverilog` and `vvp` on `PATH`. This test uses the authored V13 and V14 PCIe applications and SG writers directly.

```sh
python3 tests/run_sg_equivalence.py
```

The replay checks all 4,096 address-field values per format, both 3DW and 4DW start paths, malformed start headers, stalled data transfers, completion markers, PIO and off-line rejection. It compares observable state and native transmit data cycle by cycle. The sealed replay matched 8,238 received beats and 17,839 checked cycles.

## Compare the V16 and V17 timing cuts

Run `python3 tests/run_v17_equivalence.py` with Icarus Verilog and Verilator on
your path. The PCIe replay compares all 160 captured bits and the SG/BAR
handshakes. The ProRes test checks the LEVEL classification over the reachable
books and compares coefficients, terminal statuses and handshake cycles with
V16 under stalls and malformed input.

## Compare the V18 and V19 timing cuts

Run `python3 tests/run_v19_equivalence.py` with Icarus Verilog and Verilator.
The test compares PCIe sampling and native SG and BAR traffic with V18. The
Bank A test compares both arbiters' payloads and handshakes through stalled
read replies, persona contention, AXI faults and resets. [V19 source and directed test receipt](../../../../benchmarks/hawkeye/pr-common-v19-source-audit.json)

V19 places RX131 in bit 5 of the existing `dont_replicate` capture bank.
The attribute requests shared physical use of that capture's Q output. After
the fit, run the audit from the built project. Use an absolute repository
path and a new report directory.

```sh
quartus_sta -t "$REPO/loadouts/hawkeye/quartus/common-pr/tests/audit_v19_rx_captures.tcl" \
  hawkeye_prores_av1_fit "$V19_CAPTURE_AUDIT"
quartus_sta -t "$REPO/loadouts/hawkeye/quartus/common-pr/tests/audit_v19_pio_read_word.tcl" \
  hawkeye_prores_av1_fit "$V19_PIO_AUDIT"
```

TimeQuest must find each of the four canonical registers. The audit
enumerates Fitter aliases and any surviving unscoped RX131 name, and reports
setup and hold from the HIP clock at all four corners. Each RX131 detail
should originate at `wys|rx_st_data[131]`. Report any duplicate and its
margins separately from whether the full build meets timing.
The Bank A audit checks the read payload and arbitration-to-mask timing and
reports whether any timed path from the original AR FIFO survives.

V19 closed Bank A setup at +0.025 ns and passed both named audits. Global
setup still missed by 0.128 ns in the PCIe receive domain. The routed
endpoint inventory includes the remaining capture copies. [V19 routed timing and exported artifact hashes](../../../../benchmarks/hawkeye/pr-common-v19-fit.json)

## Compare the V19 and V20 PCIe captures

Run `python3 tests/run_v20_equivalence.py` with Icarus Verilog. The replay
compares all stored RX bits, SG and BAR traffic against V19, and checks both
values on each new scoped bit. V20 extends the existing `dont_replicate`
capture bank to RX103, RX133 and RX134 after V19 routed each with a physical
copy. The two LTSSM changes are location assignments for the existing vendor
hard-IP capture registers. Each selected site has a four-corner positive
setup and hold witness for the same device and hard-IP signal. [V20 donor ledger](v20/donor-ledger.json)

After routing V20, run the named audit from the built project with the test
path resolved. It reports setup and hold at all four corners for both LTSSM
captures and the five RX inputs. It includes generated aliases and any
surviving original names for the scoped bits.

```sh
quartus_sta -t "$COMMON_PR_RECIPE/tests/audit_v20_pcie_captures.tcl"   hawkeye_prores_av1_fit "$V20_CAPTURE_AUDIT"
```

## V20 placement failure and guarded revision

Original V20 synthesized successfully. Fitter placement validation rejected
`ltssmstate_r[1]` at `FF_X13_Y45_N49` inside the reserved `codec_region`.
The `v20` profile preserves the exact failing inputs. [V20 fit failure receipt](../../../../benchmarks/hawkeye/pr-common-v20-fit-failure.json)

V20 R2 uses `FF_X11_Y18_N2`, which is outside both its reservation and the
Common V2 donor reservation. The same Common V2 hard-IP capture had at least
+0.280 ns setup and +0.987 ns hold at that site across four corners. The
materializer checks every explicit PCIe FF placement in each R2 revision
against its reserved codec rectangles. R2 has source and simulation evidence.
The routed timing and live PR gates remain open. [V20 R2 donor ledger](v20-r2/donor-ledger.json)

```sh
python3 tests/check_v20_r2_placement.py
python3 tests/check_geometry_profile.py "$ASSETS" --profile v20-r2
python3 tests/run_v20_equivalence.py --profile v20-r2
```

## V20 R3 PCIe placement follow-up

The routed R3 fit closed RX146 and RX86 with positive setup and hold at all four corners. PCIe setup still misses by 0.015 ns, and static mailbox setup misses by 1.371 ns. The named clock audit verified all 37 PR request bits and three live status bits. [R3 routed fit](../../../../benchmarks/hawkeye/pr-common-v20-r3-fit.json) · [R3 clock and CDC audit](../../../../benchmarks/hawkeye/pr-common-v20-r3-clock-cdc.json)

R2 assembled, exported the static partition and passed its clock and CDC
checks. PCIe setup fell short by 0.070 ns at RX146 and 0.016 ns at RX86.
[List of routed paths and checks](../../../../benchmarks/hawkeye/pr-common-v20-r2-fit.json)

V20 R3 pins RX146 at `FF_X11_Y16_N59` and moves RX86 to `FF_X11_Y21_N20`.
Both locations have positive setup and hold witnesses at all four operating
conditions in earlier Common PR builds. They are outside the reserved codec
region. Each R3 template preserves all other assignments and the complete
clock and CDC constraints. The static base has a new identity. Its routing
and its own static export must qualify before building or loading matched
partial images. [R3 donor evidence](v20-r3/donor-ledger.json)

```sh
python3 prepare.py v20-r3 "$ASSETS" "$V20_R3_BUILD"
python3 prepare.py v20-r3 "$ASSETS" "$V20_R3_P10_BUILD" --geometry-1440
python3 tests/check_v20_r3_placement.py
python3 tests/check_geometry_profile.py "$ASSETS" --profile v20-r3
python3 tests/run_v20_equivalence.py --profile v20-r3
```

## V20 R4 static mailbox and PCIe capture follow-up

R3 closed RX146 and RX86. Its remaining PCIe misses were RX101 and its
physical copy, plus LTSSM0. The new 125 MHz mailbox miss went from the
address aperture check to the memory request payload register enables.
[V20 R3 routed timing](../../../../benchmarks/hawkeye/pr-common-v20-r3-fit.json)

R4 places the single scoped RX101 capture and LTSSM0 at measured positive
sites outside the codec reservation. The mailbox now captures address and
write data on any accepted mailbox CSR `0x72`. A rejected CSR may therefore
change the inactive address/data outputs. It still returns the same error in
the same cycle, with no DDR request. The cut keeps accepted memory requests,
bank and direction, and the PR and frame lease boundaries cycle-equivalent.
Clock and CDC assignments remain as in R3. The fit passed setup for RX101 at
+0.312 ns, LTSSM0 at +0.262 ns and mailbox approval at +1.286 ns. Five other direct
PCIe capture paths miss setup, with the worst at −0.107 ns. The 147-clock audit
verified all 37 PR request bits and three live status bits. [R4 source donors](v20-r4/donor-ledger.json) · [R4 routed timing](../../../../benchmarks/hawkeye/pr-common-v20-r4-fit.json) · [R4 clock and CDC audit](../../../../benchmarks/hawkeye/pr-common-v20-r4-clock-cdc.json) · [Residual capture donors](../../../../benchmarks/hawkeye/pr-common-v20-r4-residual-donors.json)

```sh
python3 prepare.py v20-r3 "$ASSETS" "$V20_R3_BUILD"
python3 prepare.py v20-r4 "$ASSETS" "$V20_R4_BUILD"
python3 prepare.py v20-r4 "$ASSETS" "$V20_R4_P10_BUILD" --geometry-1440
python3 tests/check_geometry_profile.py "$ASSETS" --profile v20-r4
python3 tests/run_v20_equivalence.py --profile v20-r4
python3 tests/run_v20_r4_mailbox_equivalence.py \
  "$V20_R3_BUILD/inputs/common/shell/hawkeye_control_mailbox.sv" \
  "$V20_R4_BUILD/inputs/common/shell/hawkeye_control_mailbox.sv" \
  "$V20_R4_BUILD/inputs/common/hawkeye_frame_pkg.sv"
```

## V20 R5 PCIe capture follow-up

R4 removed the static mailbox timing path, and its RX101 and LTSSM0
captures passed. R5 moves RX142, RX145, and RX131 to measured donor sites.
It gives RX107 one capture register with replication disabled, so both
consumers use the same sampled bit on the same cycle. The source proof
checks all 4,096 BAR offsets in both TLP formats, normal and malformed
SG writes, TX stalls, and offline and link-loss behavior.
[R4 routed evidence](../../../../benchmarks/hawkeye/pr-common-v20-r4-fit.json)
[R5 donor evidence](v20-r5/donor-ledger.json)

R5 assembled and exported the static region at 42,713 ALMs, 154 M20Ks, and
66 DSPs. The 37 request paths, three status paths, and four updated PCIe
capture groups passed their named audits. Five other PCIe capture paths
or aliases missed setup by up to 0.142 ns. The Bank A verification path
missed by 0.043 ns. The static export is timing-unqualified.
[R5 routed evidence](../../../../benchmarks/hawkeye/pr-common-v20-r5-fit.json)

```sh
python3 prepare.py v20-r5 "$ASSETS" "$V20_R5_BUILD"
python3 prepare.py v20-r5 "$ASSETS" "$V20_R5_P10_BUILD" --geometry-1440
python3 tests/check_geometry_profile.py "$ASSETS" --profile v20-r5
python3 tests/run_v20_equivalence.py --profile v20-r5
```

## V20 R6 Bank A verification and PCIe capture follow-up

R6 puts Bank A verification operands through the existing capture stage and
retains the write fence through comparison. RX94, RX98, RX106, and RX140 each
use a single capture register. These are the three fixed placements, with
prior evidence from the same Arria 10 HIP port.

| HIP bit | Site | Donor STA |
| --- | --- | --- |
| RX94 | `FF_X19_Y35_N44` | +0.586 ns setup and +0.838 ns hold across four corners. [P2 timing](../../../../benchmarks/hawkeye/hevc-av1-1080-native-lease-address-v6-residual-pcie-fit.json) |
| RX98 | `FF_X11_Y17_N10` | +0.055 ns setup at slow 900 mV and 0 °C. Report SHA-256 `7503558b96ecb9ef422e2de17535118195c27e255aa4c2c3d527d8a0df052bfc`, lines 132503 and 132547. |
| RX106 | `FF_X11_Y18_N34` | +0.068 ns setup at slow 900 mV and 0 °C. Report SHA-256 `a43af425e9515445c1fd079761ca499c18eaba45a90864a01c56397fe39d6e5e`, lines 132783 and 132827. |

The fitter selects RX140's site. The source replay matched 8,260 receive offers
and 18,150 cycles, and independently walked all 160 packet inputs. The Bank A
write response moves one cycle later, with exact read and write responses.
Bank B matched cycle for cycle. Verify every capture and alias at all four
corners and rerun the global, mailbox and PR path audits before exporting an
acceptance base. [R6 RTL replay](v20-r6-replay.json)

```sh
python3 stage_r6.py stage "$ASSETS" "$V20_R6_BUILD"
python3 stage_r6.py replay "$V20_R6_BUILD" "$V20_R6_REPLAY" --verilator "$VERILATOR"
```

## Prepare the fixed physical switch playlist

The farm playlist boots persona 1 and runs P1 → P2 → P1 → P2 → P10 → P2. Each segment has six AV1 outputs. The HEVC segments use two complete I/P/P GOPs with two distinct decoded source pictures. The transcript checks partial-image digests, fenced output bytes, generation increments and sampled PCIe Gen3 ×8 continuity. The campaign checks restoration of the original clocks, SRAM and farm PCIe state. This playlist exercises switching over BAR0.

Fit the static base and then `prores_av1_impl`, `hevc_av1_impl` and `hevc_av1_1440_impl` under that base. Supply the `preparation.json` from the tracked project generator, a successful Fitter and Assembler report, and the complete TimeQuest summary for each revision. All five timing checks must pass. The three implementations must share the exported static QDB, baseline SOF and masks, and PR bitstream ID. Complete the named clock and CDC audits for the fitted build as described above.

The fixture root is the lab's `build/hawkeye-bench` archive. Supply `prores-av1-held-out-v2`, `hevc-av1-1080p-eight-gop-v1` and `hevc-av1-1440p-eight-gop-v1` with their original manifests and packets. The materializer pins each manifest and every packet it uses. The [ProRes fixture builder](../../transcoder/bench/prepare_smoke_bundle.py) and [HEVC fixture builder](../../transcoder/bench/prepare_spatial_hevc_bundle.py) document the inputs used to prepare those archived bundles.

```sh
bench="$REPO/loadouts/hawkeye/transcoder/bench"
python3 -B "$bench/prepare_pr_playlist.py" \
  "$COMMON" "$COMMON" "$COMMON" "$COMMON" "$FIXTURE_ROOT" "$NEW_STAGE" \
  --expiry "$REVIEWED_UTC_CUTOFF"
python3 -B "$bench/test_pr_playlist.py" -v
```

Use separate directories for the three implementation arguments when fitting the revisions separately. The cutoff uses `YYYYMMDDHHMMSSZ`. The stage contains the generated BAR C source, the compiled farm-compatible executable, route fixtures, partial images, `plan.json` and the installer. Retain the printed plan and installer SHA-256 values for the administrator's review. The offline tests compile the actual host helper, verify each staged digest, exercise all six segments with a fake BAR transport, and reject mismatched static QDB and negative timing.

Once the administrator has reviewed the staged directory and verified the installer digest, install the exact package from an administrator-controlled location on the farm. The installer verifies every staged file before installing a grant for the single fixed Python command. Both the grant and the installer check the supplied expiry.

```sh
sudo /usr/bin/python3 -IB /path/to/reviewed-stage/install_farm_pr_playlist.py
```

Stage the checked Tcl files under the lab worktree with the existing [restoration assets and locks](../../tests/prores-lt-functional/farm-campaign.md#staged-sram-lab). Keep the common project, fixture root and result directory under the workspace mounted by Quartus. Set the lab worktree, farm SSH destination and an FFmpeg with dav1d and libaom. From the workstation, run the common SOF through the campaign so the board-ready handshake and restoration surround the farm command.

```sh
export HAWKEYE_LAB_WORKTREE="$LAB"
export HAWKEYE_LAB_TCL="$LAB/transcoder/bench"
export HAWKEYE_FARM_HOST="$FARM_HOST"
export HAWKEYE_PR_FFMPEG="$FFMPEG"
python3 -B "$bench/run_sram_campaign.py" \
  "$COMMON/output_files/hawkeye_prores_av1_fit.sof" \
  "$FIXTURE_ROOT/prores-av1-held-out-v2" "$NEW_RESULT" \
  --persona 1 --count 6 --transport pr-playlist --pr-plan "$NEW_STAGE/plan.json"
```

The campaign verifies both independent decoder reconstructions and writes `pr-playlist-receipt.json` after restoration. The software can also check a saved result with `pr_playlist_capture.py CAMPAIGN PLAN IMAGE --ffmpeg "$FFMPEG"`.

The recovered lab sources were `common-pr-geometry/farm_pr_playlist.py` (`7b85341ae7720b25d3a66498e6b44a826abb0f740757429e1b7f5ca3e26093ea`) and `stage_playlist.py` (`d263988f7b77db0c54325d3e1240ddebd54b47f6630054ed4da3b70b40def89c`). The historical generated BAR C source (`d08ed89c4023609bf2e86a937c5e2685c080d2527db295d4754802cb4898d2f9`) matched the archived farm source. The tracked materializer builds from the current checked BAR C and routes P10 through its dedicated 1440p aperture.
