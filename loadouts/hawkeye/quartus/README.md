# HawkEye 1080p diagnostic projects

Four 1080p diagnostic projects exercised on HawkEye PCB 5B23 share the host mailbox, DDR adapters and board support. The manifests pin the common sources, route-specific RTL, external Quartus assets and original fitted image for each route. [ProRes to HEVC manifest](prores-hevc-1080p/manifest.json) · [ProRes to AVC manifest](prores-avc-1080p/manifest.json) · [ProRes to AV1 manifest](prores-av1-1080p/manifest.json) · [HEVC to AV1 manifest](hevc-av1-1080p/manifest.json)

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

Run the preparation script with Python 3.11 or newer. It checks every configured source digest before writing a fresh project directory. The default profile is `prores-hevc-1080p`. Use a separate output directory for each profile.

```sh
python3 prepare.py "$ASSET_DIRECTORY" "$HEVC_BUILD_DIRECTORY"
python3 prepare.py --profile prores-avc-1080p "$ASSET_DIRECTORY" "$AVC_BUILD_DIRECTORY"
python3 prepare.py --profile prores-av1-1080p "$ASSET_DIRECTORY" "$PRORES_AV1_BUILD_DIRECTORY"
python3 prepare.py --profile hevc-av1-1080p "$ASSET_DIRECTORY" "$HEVC_AV1_BUILD_DIRECTORY"

# Compile from either generated directory.
cd "$AVC_BUILD_DIRECTORY"
quartus_sh --flow compile hawkeye_prores_av1_fit -c hawkeye_prores_av1_fit
```

All four relocated source trees passed board-top elaboration and matched the original assignment order and direct input hashes. The ProRes to AVC recipe also carries two inactive HEVC ROM files from the common source manifest.

| Original fitted image | Exact outputs | Worst setup slack | Worst hold slack |
| --- | ---: | ---: | ---: |
| [ProRes to HEVC I_PCM](../../../benchmarks/hawkeye/physical-prores-hevc-bar0.json) | 6 | −2.948 ns | −1.028 ns |
| [ProRes to AVC I_PCM](../../../benchmarks/hawkeye/physical-prores-avc-bar0.json) | 6 | −2.648 ns | −1.029 ns |
| [ProRes to AV1](../../../benchmarks/hawkeye/physical-retimed-bar0.json) | 6 | −0.814 ns | +0.015 ns |
| [HEVC to AV1](../../../benchmarks/hawkeye/physical-hevc-av1-1080-24-bar0.json) | 24 | −1.995 ns | −1.048 ns |

Clean-clone fits still need routed timing reports. [Host replay](../README.md) · [Hardware acceptance plan](../../../docs/hawkeye-hardware-demo-plan.md)
