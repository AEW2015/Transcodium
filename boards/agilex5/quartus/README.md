# Modular ES dual-codec V4 Quartus project

This is the frozen hardware configuration that accepted compressed ProRes 422 Standard pictures or restricted HEVC pictures and emitted 1080p AV1. It uses the Modular ES `A5ED065BB32AE6SR0` device, Gen3 ×4 GTS endpoint, Bank 2B DDR4, a 100 MHz codec clock, and staged PCIe DMA. Two independent six-picture ProRes captures on this image produced 11,093 and 11,676 bytes. The integrated Quartus 26.3 fit used 36,636 ALMs, 283 M20K blocks and 36 DSP blocks. Other codec experiments and the long-duration HEVC benchmarks have their own image identities. [Board evidence and verification](../../../benchmarks/agilex5/README.md)

The [V4 sources](v4) contain all 59 codec RTL files, six endpoint RTL files, the original QPF/QSF, timing constraints and the ProRes clock crossing constraints. They preserve the exact source bytes used for the archived hardware run. The port's source manifest also covers 538 local board or vendor inputs. Obtain those inputs from the matching lab archive, under `work/platform/pcie-es-uhd-ddr-prores-dual-v4/` in the Agilex 5 HEVC-to-AV1 workspace. Quartus and the applicable vendor IP/device licenses are required for compilation. [Endpoint license and vendor notices](ENDPOINT_LICENSE)

| External input in the archive | Content |
| --- | --- |
| `src/` | Configured and generated GTS PCIe hard IP, system PLL, reset sequencer and Reset Release |
| `bank2b/` | Matched ES Bank 2B pin assignments, EMIF, calibration and clock-crossing support |
| `vendor/` | Reset control and resynchronizer from the Quartus installation, with the lab provenance record |

## Verify and stage

Run from the Transcodium root. Python 3 performs all file checks. The repository stores the original source manifest and pins its SHA-256. `list` reports the source location and expected hash for every entry. Bare `verify` checks the published RTL and constraints directly from a clone. Supplying the archive checks all 607 inputs. `--image` also checks the optional archived SOF against the hash recorded by the board test.

```sh
tool=boards/agilex5/quartus/project.py
archive=/path/to/agilex5-hevc-av1/work/platform/pcie-es-uhd-ddr-prores-dual-v4
python3 "$tool" list
python3 "$tool" verify
python3 "$tool" verify "$archive" --image
build=$(mktemp -d)
python3 "$tool" stage "$archive" "$build/v4"
python3 "$tool" verify "$build/v4"
(cd "$build/v4" && quartus_sh --flow compile codec_pio)
```

Staging takes the 69 published inputs from this repository and the remaining inputs from the three archive directories. It verifies the bytes written to the fresh project and publishes the directory only after all 607 files pass. Existing destinations are preserved. The result starts without a Quartus database or programming image. On the freshly staged project, `quartus_syn --analysis_and_elaboration codec_pio` completed under Quartus Prime Pro 26.3 with zero errors. Design Assistant reported one medium-severity and two low-severity rules with violations. A reroute requires its own TimeQuest checks. The historical image hash identifies the board-tested SOF supplied with the original archive.

The archived configuration predates the paired ProRes entropy optimization. Its pinned `v4/codec/prores_coefficients.sv` preserves the deployed decoder for A/B testing newer designs. Clock-domain constraints and project source order are part of the same hash check.
