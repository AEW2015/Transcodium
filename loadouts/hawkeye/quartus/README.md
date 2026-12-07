# HawkEye 1080p ProRes to HEVC project

This source snapshot contains the host mailbox, DDR adapters, codec RTL, and constraints for the standalone 1080p ProRes 422 Standard → HEVC I_PCM image exercised on HawkEye PCB 5B23. The manifest pins the device, base ID, source bytes and external Quartus assets from the physical replay. [Hardware receipt](../../../benchmarks/hawkeye/physical-prores-hevc-bar0.json)

Generate the board support projects with Quartus Prime Pro 26.3 build 114 and the pinned HawkEye submodule.

```sh
git submodule update --init boards/arria10-hawkeye-20g-48
board=$(git rev-parse --show-toplevel)/boards/arria10-hawkeye-20g-48
"$board/scripts/prepare.sh" pcie-native-sg
"$board/scripts/prepare.sh" sfp
"$board/scripts/prepare.sh" ddr4-1600
```

Create an asset directory with symlinks named as shown below. Point each QIP symlink at the generated file within its complete project tree. The script uses the resolved location so Quartus can load the QIP’s relative dependencies. Digests are recorded in the [project manifest](prores-hevc-1080p/manifest.json).

| Asset names | Origin |
| --- | --- |
| `native_hip.qip` | Native PCIe scatter-gather project |
| `loopback_reset.qip`, `loopback_phy.qip`, `loopback_atx.qip` | SFP fabric project with the Gck0 156.25 MHz variant |
| `memory_ref_iopll.qip`, `ed_bank_a_bank_b_emif.qip`, `ed_synth_bank_b_emif.qip` | Dual-bank DDR4-1600 project |
| `altera_reset_synchronizer.v`, `altera_std_synchronizer_nocut.v` | Matching Quartus simulation support sources |

Run the preparation script with Python 3.11 or newer. It checks every configured source digest before writing a fresh project directory.

```sh
python3 prepare.py "$ASSET_DIRECTORY" "$BUILD_DIRECTORY"
cd "$BUILD_DIRECTORY"
quartus_sh --flow compile hawkeye_prores_av1_fit -c hawkeye_prores_av1_fit
```

The relocated project passed board-top elaboration and matched the original ordering of assignments and direct input hashes. The original fitted image returned six exact held-out pictures and had −2.948 ns setup and −1.028 ns hold slack. A new fit from the relocated tree still needs a routed timing report. [Host replay](../README.md) · [Hardware acceptance plan](../../../docs/hawkeye-hardware-demo-plan.md)
