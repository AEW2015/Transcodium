# Agilex 5 Modular ES codec project

The design targets the Modular **engineering-sample** device `A5ED065BB32AE6SR0`. A Gen3 ×4 GTS PCIe endpoint feeds either the restricted HEVC decoder or the progressive ProRes 422 Standard decoder. Both paths use Bank 2B DDR4 and emit 1080p AV1. The V4 hardware measurements apply to the original lab image. The source here keeps its active codec, board constraints and host ABI. [Board results](../../../benchmarks/agilex5/README.md)

## Recreate the project

Use Python 3.8+ and a licensed Quartus Prime Pro 26.3 installation with Platform Designer, Agilex 5 ES device support, GTS PCIe and DDR4 EMIF IP. Run from the repository root in the Quartus shell. Set `QUARTUS_ROOTDIR` to the installation's `quartus` directory, for example `/opt/altera/quartus`.

```sh
tool=boards/agilex5/quartus/project.py
build=boards/agilex5/build/codec_pio
python3 "$tool" verify
python3 "$tool" create "$build"
python3 "$tool" verify "$build"
```

Open `boards/agilex5/build/codec_pio/codec_pio.qpf` in Quartus. For a full compile, run `quartus_sh --flow compile codec_pio` from the created directory and review that fit's TimeQuest results. Each `create` invocation takes a fresh destination and keeps deployment and generation logs under `logs/` there.

## Build inputs

| Input | Source |
| --- | --- |
| Codec and endpoint RTL, QPF/QSF, timing and Bank 2B pin assignments | [Editable project source](design), including the memory pin mapping for the 8 GiB ×32 DDR4-1600 ES interface |
| GTS PCIe, System PLL, Reset Release and GTS Reset Sequencer | Four catalog components in [ip-config.json](ip-config.json), including the 128-bit Gen3 ×4 configuration, 4 KiB BAR0 and 250 MHz PLD clock |
| DDR4 EMIF and AXI-Lite calibration driver | Two catalog components in [ip-config.json](ip-config.json), including physical lane swizzle, DDR4 timing, 800 MHz memory clock and 150 MHz reference clock |
| PCIe reset controller and resynchronizer, two clock-domain synchronization primitives | Installed vendor HDL from `ip/altera/` beside `QUARTUS_ROOTDIR`. `python3 "$tool" list` prints exact paths. [Endpoint license and vendor notices](ENDPOINT_LICENSE) |

`create` copies the authored design and four installed library files, invokes `ip-deploy` and `qsys-generate` for each catalog IP, and writes all products in the build directory. The command reads back the configured parameters from each IP. The project check validates its QSF source list, HDL and timing includes, the six generated QIPs, their synthesis wrappers and the local files referenced by them. Git tracks the design inputs and ignores the entire build directory, including generated HDL, QIPs, databases, reports and programming images.

Quartus Prime Pro 26.3 build 114 selected DDR4 EMIF IP 4.3.1. The archived board image used 4.3.0. Across all six IPs, the recreated configurations match the archive on 1,584 module parameters and 179 top-level ports, including their directions and widths. Rebuilding with the newer IP requires a fresh fit and board validation before claiming the archived timing or cadence.
