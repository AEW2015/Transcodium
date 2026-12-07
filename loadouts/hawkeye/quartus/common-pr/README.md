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

The Quartus revisions are `hawkeye_prores_av1_fit`, `prores_av1_impl`, `hevc_av1_impl` and `hevc_av1_1440_impl`. V13 registers all four. The default V14 through V18 projects register the static base and both 1080p implementations. `--geometry-1440` adds the matching 1440p implementation. All five optional 1440p implementations have been materialized and linted. The V15 base assembled with −0.225 ns worst setup slack. The V16 source stages the Bank A raster token and moves PCIe captures at bits 145 and 154. The V17 source narrows ProRes LEVEL feedback and places eleven PCIe RX capture registers. The V18 source updates four PCIe capture positions and preserves the V17 data path and SDC. A timing-qualified base and its newly exported static QDB and masks are required before assembling matched partial images. [V13 fit receipt](../../../../benchmarks/hawkeye/pr-common-v13-fit.json) · [V14 fit receipt](../../../../benchmarks/hawkeye/pr-common-v14-fit.json) · [V15 fit receipt](../../../../benchmarks/hawkeye/pr-common-v15-fit.json) · [V16 source audit](../../../../benchmarks/hawkeye/pr-common-v16-source-audit.json)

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
```

The manifest also pins Verilog includes and the 1440p coefficient ROM. `prepare.py` validates those dependencies and records both the archived and relocated QSF hashes in `preparation.json`. The generated QSFs retain the exact source ordering, project revision type, locations and clock constraints. The implementation QSFs name `pr_static.qdb` at the project root. Select the base revision first when building from this source package. The optional V14 through V18 implementations preserve the codec partition ports and advertise persona 10 for 2560×1440 HEVC to AV1. Its output address is `0x00b40000` and its input limit is 65,536 bytes per access unit. Each partial implementation requires the static QDB and assembly masks from its own timing-qualified base. Run `python3 tests/check_geometry_profile.py "$ASSETS" --profile v18` to test the V18 materialization. [Portable source validation](source-validation.json)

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
