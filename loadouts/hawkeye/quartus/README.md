# HawkEye 1080p ProRes to PCM projects

The two standalone 1080p ProRes 422 Standard transcoders exercised on HawkEye PCB 5B23 share the host mailbox, DDR adapters and Quartus assignments. The default HEVC I_PCM recipe pins the device, base ID, common source files and external Quartus assets. The AVC I_PCM recipe pins the shared manifest and supplies the board top, PCM persona and PCM memory wrapper used on the board. [HEVC manifest](prores-hevc-1080p/manifest.json) · [AVC manifest](prores-avc-1080p/manifest.json)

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

Run the preparation script with Python 3.11 or newer. It checks every configured source digest before writing a fresh project directory. Select the AVC profile explicitly and use separate output directories for the two routes.

```sh
python3 prepare.py "$ASSET_DIRECTORY" "$HEVC_BUILD_DIRECTORY"
python3 prepare.py --profile prores-avc-1080p "$ASSET_DIRECTORY" "$AVC_BUILD_DIRECTORY"

# Compile from either generated directory.
cd "$AVC_BUILD_DIRECTORY"
quartus_sh --flow compile hawkeye_prores_av1_fit -c hawkeye_prores_av1_fit
```

Both relocated source trees passed board-top elaboration and matched the original assignment order and direct input hashes. The shared recipe also carries two inactive HEVC ROM files in the AVC output directory. Each original fitted image returned six exact held-out pictures.

| Original fitted image | Worst setup slack | Worst hold slack |
| --- | ---: | ---: |
| [ProRes to HEVC I_PCM](../../../benchmarks/hawkeye/physical-prores-hevc-bar0.json) | −2.948 ns | −1.028 ns |
| [ProRes to AVC I_PCM](../../../benchmarks/hawkeye/physical-prores-avc-bar0.json) | −2.648 ns | −1.029 ns |

A new fit from either relocated tree still needs a routed timing report. [Host replay](../README.md) · [Hardware acceptance plan](../../../docs/hawkeye-hardware-demo-plan.md)
