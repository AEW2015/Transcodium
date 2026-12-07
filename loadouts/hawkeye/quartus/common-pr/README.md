# HawkEye Common PR source recipes

The two source profiles target HawkEye PCB 5B23 with Arria 10 FPGA `10AX048E4F29E3SG`. Use Quartus Prime Pro 26.3 build 114 with Arria 10 device support. The materializer verifies the exact authored inputs and external IP entry points. It keeps the assignment order of every preserved Quartus revision while relocating file operands.

| Profile | Lab base ID | Available revisions |
| --- | --- | --- |
| `v13` | `5a4bdc21d166e7e6eabab304caf6448bb1f6122a53ed8854923362b0e146abba` | Static base, 1080p ProRes → AV1, 1080p HEVC → AV1, 1440p HEVC → AV1 |
| `v14` | `c81e51db9401235ad5ed1b8efae34c5692a498f760d4e865423575ce754ca2e9` | Static base, 1080p ProRes → AV1, 1080p HEVC → AV1, optional 1440p HEVC → AV1 |

The Quartus revisions are `hawkeye_prores_av1_fit`, `prores_av1_impl`, `hevc_av1_impl` and `hevc_av1_1440_impl`. V13 registers all four. The default V14 project registers the static base and both 1080p implementations. `--geometry-1440` appends the exact V14 1440p implementation to that project. Both common bases assembled and missed routed setup. The V14 1440p implementation has been materialized and linted. A positive routed base and its newly exported static QDB and masks are required before assembling matched partial images. [V13 fit receipt](../../../../benchmarks/hawkeye/pr-common-v13-fit.json) · [V14 fit receipt](../../../../benchmarks/hawkeye/pr-common-v14-fit.json) · [V14 RTL audit](../../../../benchmarks/hawkeye/pr-common-v14-source-audit.json)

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
```

The manifest also pins Verilog includes and the 1440p coefficient ROM. `prepare.py` validates those dependencies and records both the archived and relocated QSF hashes in `preparation.json`. The generated QSFs retain the exact source ordering, project revision type, locations and clock constraints. The implementation QSFs name `pr_static.qdb` at the project root. Select the base revision first when building from this source package. The optional V14 implementation preserves the codec partition ports and advertises persona 10 for 2560×1440 HEVC to AV1. Its output address is `0x00b40000` and its input limit is 65,536 bytes per access unit. It requires the static QDB and assembly masks exported by the timing-qualified V14 base. Run the materialization regression with `python3 tests/check_geometry_profile.py "$ASSETS"`. [Portable source validation](source-validation.json)

## Run the SG differential test

Use Python 3.11 or later and Icarus Verilog with `iverilog` and `vvp` on `PATH`. This test uses the authored V13 and V14 PCIe applications and SG writers directly.

```sh
python3 tests/run_sg_equivalence.py
```

The replay checks all 4,096 address-field values per format, both 3DW and 4DW start paths, malformed start headers, stalled data transfers, completion markers, PIO and off-line rejection. It compares observable state and native transmit data cycle by cycle. The sealed replay matched 8,238 received beats and 17,839 checked cycles.
