# Reduced SCU200 FPGA AV1 · SU65P resource budget

[Build and run](../../README.md) · [Paired notebook](../../camera-paired-fpga-av1.ipynb) · [Measured results](quality90/README.md) · [Source checks](verify.sh)

The selected `quality90g30` profile is a one-tile Q80 encoder for the
SCU200 Rev B. It reduces the logic and on-chip storage needed by the
two-tile [IMX477 example](https://github.com/AEW2015/Transcodium/tree/scu200-imx477-q80-paired).
SU65P is the sizing target. No SU65P package, pinout, memory controller,
PCIe configuration, timing or hardware operation has been qualified here.

## Where the resources go

| Resource | SCU200 live route | SU65P capacity | Projected use | SCU200 replay route |
| --- | ---: | ---: | ---: | ---: |
| LUT | 21,579 | 30,000 | 71.93% | 18,672 |
| Registers | 27,030 | 60,000 | 45.05% | 24,361 |
| BRAM36 equivalents | 91 | 108 | 84.26% | 83 |
| DSP | 100 | 144 | 69.44% | 95 |
| UltraRAM | 0 | 0 | None available | 0 |

The [budget check](../budget.py) applies an 85% ceiling to each resource
and requires timing and routing to pass. BRAM is closest to the limit.
Of the 91 tiles, 22 belong to PCIe, eight to the camera, 12 to the image
window, 48 to the 192 KiB payload store and one to probability adaptation.
One more full BRAM36 would exceed the planning limit. LPDDR5X still holds
source frames and reconstructed references.

## Source map

| Part | Role |
| --- | --- |
| [Build wrapper](../../build-su65.sh) and [preparation](../prepare.py) | Copy the checkout's RTL and Vivado sources into a fresh directory, then apply the one-tile and split-memory changes. |
| [Camera](../../rtl/imx477_compact_demosaic.sv) and [pattern](../pattern/imx477_pattern.sv) | Compact Bayer reconstruction and an optional synthetic input. |
| [Base overlay](apply.py), [serial DCT](dct/README.md) and [wide worker](wide/README.md) | Share transform arithmetic and establish the single-column design. |
| [Real-time overlay](realtime.py) and [worker experiments](fastworker/README.md) | Adapt the camera output and supply the intermediate worker used by the quality profile. |
| [Quality worker](quality90/worker.sv), [entropy coder](quality90/entropy/README.md) and [periodic refresh](quality90/periodic.py) | Retain 28 luma positions, encode chroma DC, separate coefficient production from coding and refresh every 30 successful pictures. |
| [Camera DMA](transport/README.md) and [wide output](fastdma/README.md) | Return the AV1 prefix, matching raw frame and CPR3 footer with one completion. |
| [Replay DMA](quality90/replay/README.md) | Feed a separate SCU200 image with host I420 over PCIe. |
| [Software oracle](quality90/model/README.md) and [fixture tools](../fixtures/README.md) | Compare single-tile outputs with a specialized libaom model. |
| [Streaming experiment](stream/README.md) | Explore a separate intra-only producer with a host packer. Its results do not describe the paired hardware profile. |

## Reproduce the RTL without Vivado

From `boards/scu200/source`, [generate the assets](../../README.md#build)
and run `bash camera/imx477/ports/su65/verify.sh`. The last line should be
`SU65_REDUCED_PASS`. The script stages the camera and replay designs, then
uses Python and Icarus Verilog 12. Use `SCU200_IVERILOG_ROOT` only for an
unpacked Debian x86-64 installation whose `usr` directory contains both
`bin/iverilog` and `lib/x86_64-linux-gnu/ivl`.

For the individual module exercises below, run from
`boards/scu200/source/camera/imx477`. The variable names are also used in
the linked module READMEs. A stage called `route` here prepares the files
for a subsequent build. Python alone never starts implementation.

```bash
work=$(mktemp -d)
staged="$work/camera"
replay="$work/replay"
baseline="$work/baseline"
common=(--store bram192 --tiles 1 --fabric split --stage route)
python3 -B ports/prepare.py "$staged" "${common[@]}" --mode paired-fast --dct quality90g30
python3 -B ports/prepare.py "$replay" "${common[@]}" --mode replay --read-window 4 --dct quality90g30
python3 -B ports/prepare.py "$baseline" "${common[@]}" --mode paired-fast --dct shared
bash ports/su65/quality90/tests/run.sh "$staged"
bash ports/su65/quality90/replay/test.sh "$replay"
```

The camera and replay stages use the public SCU200 RTL in this checkout.
Apply scripts modify a staging directory. Always start from an empty
directory and keep generated projects and assets outside the source tree.
Earlier component results and experiments are labeled separately from
the [selected profile's hardware measurements](quality90/measurements.json).
