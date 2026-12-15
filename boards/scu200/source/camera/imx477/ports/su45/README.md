# SU45P · IMX477 to AV1 with on-chip storage

[Build and run on SCU200](../../README.md) · [Live AV1](../../camera-av1-low-latency.ipynb) · [Paired camera and VMAF](../../camera-paired-su45-experiments.ipynb) · [Measurements](results.json)

A two-lane IMX477 supplies 1080p30 RAW12. The FPGA converts it to 8-bit
I420, processes overlapping strips and emits one AV1 entropy tile per
successful picture. A processor adds the headers. There is no external
frame buffer or external reference memory. The standalone target is
**XCSU45P-SBVD529-2-I**. The separate [SCU200 build](paired/README.md)
adds a raw tap and PCIe for testing the same encoder on J31.

## Build the standalone design

From `boards/scu200/source`, follow [asset setup](../../README.md#prepare-the-build)
and use Vivado 2026.2. Each command starts in a new
`camera/imx477/build/ports/su45.*/camera` directory.

```bash
bash camera/imx477/ports/su45/build.sh stage
bash camera/imx477/ports/su45/build.sh ip
bash camera/imx477/ports/su45/build.sh route
```

`stage` checks the transform and probability tables and writes a manifest.
`ip` also creates the project and synthesizes the MIPI CSI-2 RX subsystem
6.0 and VIO 3.0. `route` runs both steps, implements the design, checks
timing and resources and writes `su45_camera.pdi`, `su45_camera.ltx`,
`resources.json` and `image.sha256`. Inspect all reports, including CDC
and methodology warnings, before using a build.

The [original routed manifest](routed-source.sha256) records the inputs
used for the reported implementation. The published [IP script](ip.tcl)
omits a local logging helper. All hardware sources, IP settings and
constraints are unchanged. To compare a fresh implementation with an
SCU200 candidate, pass the printed SU45P camera directory and SCU200
candidate directory to the following command.

```bash
python3 -B camera/imx477/ports/su45/check.py "$target" --paired "$candidate"
```

The checker compares all 17 encoder sources and four camera sources,
then verifies the SU45P reports. [Shared hashes](shared.json) identify
the matching files in the two measured builds. The `su65_` module names
are inherited from the encoder family. The top, implementation part,
camera IP and constraints select the target device.

## What the FPGA stores

* [Strip storage](rtl/strip_store.sv) reuses luma columns as the encoder
  retires superblocks. The camera FIFO holds 1,024 YUYV pairs. The encoder
  can send bytes while later rows of the same picture are still arriving.
* [Reference storage](rtl/anchor_store.sv) packs predictors, chroma and
  quantized luma coefficients into 18-bit words. An 88 KiB logical limit
  fits in 20 BRAM36 tiles. Inter pictures use zero motion against the
  last completed keyframe in decoder slot zero. They leave that slot intact.
* The [classifier](rtl/block_cutoff.sv) chooses a luma AC cutoff of 48,
  56 or 64 per inter block at `base_q_idx = 80`. The [refresh controller](rtl/policy.sv)
  allows up to 120 pictures between keys while each inter tile costs at
  most 55% of the key and at most 408 luma blocks change. Loss of stability
  returns the interval to 30 pictures, or triggers a key next if already
  past that point. A 32 KiB or larger inter tile, reference overflow or
  abort also requests a key on the next picture.

## Processor interface

The [top](camera_top.sv) forwards a 187.5 MHz clock. On each rising
`byte_clk` edge with `byte_valid` high, accept one byte. There is no
backpressure. Budget the receiver for bursts of **187.5 MB/s**. A sensor
can overrun a stalled path. Inspect `error` and discard aborted pictures.

| Signal | Action |
|---|---|
| `byte_first`, `byte_key` | Begin a picture and latch the actual frame type. |
| `byte_data[7:0]` | Collect valid tile bytes in order. |
| `byte_last` | Include the final byte and commit the tile on success. |
| `byte_abort` on the last transfer | Discard the open tile and terminal beat. Resume on a successful key. |

The [Python packer](host/pack.py) adds the temporal delimiter, keyframe
sequence header when needed, frame header and OBU size. For a completed
tile use `pack.frame_header(pts, len(tile), key=is_key)[12:] + tile`
for a native AV1 packet. Keep the initial 12 bytes for an IVF frame
record and write `pack.ivf_header(frame_count)` once at the start of
the file. The processor does no motion estimation or re-encoding.
Use the observed key flags for every frame. For example, three successful
tiles with only the first marked key can be wrapped with this command.

```bash
python3 host/pack.py --keys 0 sample.ivf frame-0.tile frame-1.tile frame-2.tile
```

The proposed [pin assignments](camera.xdc) assume two 900 Mb/s lanes
on bank 27, a 200 MHz differential reference, 3.3 V camera controls
with I²C pull-ups and 1.8 V byte outputs on bank 67. Reserve L19 for
DCI. Camera bring-up uses VIO and external register programming. A
power-on sensor sequencer is outside this design. Check the final board
schematic and receiver timing before hardware use.

## Implementation and hardware measurements

| Vivado 2026.2 at 187.5 MHz | LUTs | FFs | BRAM36 | DSPs | Setup / hold slack |
|---|---:|---:|---:|---:|---:|
| SU45P routed | 17,049 | 17,313 | 56.5 | 79 | +0.668 / +0.010 ns |
| SU45P available | 24,000 | 48,000 | 72 | 96 | — |
| SCU200 Rev B routed with PCIe and paired tap | 21,504 | 26,396 | 78.5 | 81 | +0.718 / +0.010 ns |

Both implementations routed with zero routing errors and zero UltraRAM.
The SU45P uses 30.5 BRAM36 equivalents for strips, 20 for prediction,
one for entropy coding and five for the camera. The byte outputs have
1.283 ns setup and 0.838 ns hold margin assuming 0.50 ns receiver setup
and hold plus 0.10 ns board skew. The route retains 40 CDC-15 warnings
and 14 TIMING-18 warnings for camera and control I/O. **Physical SU45P
validation remains open.** All live measurements below used the SCU200.

| J31 input | Frames | Fixed model Mb/s | Adaptive FPGA Mb/s | Bytes saved | Mean VMAF, fixed → adaptive |
|---|---:|---:|---:|---:|---:|
| Chart | 500 | 2.916 | 2.739 | 6.04% | 93.389 → 93.448 |
| Shorter exposure, high gain | 90 | 2.362 | 2.143 | 9.28% | 91.367 → 91.283 |

The fixed model used a cutoff of 56 and a maximum key interval of 30
on the same camera inputs. The adaptive model matched every hardware
packet in both runs. Rates include AV1 headers at nominal 30 fps and
exclude IVF and transport. VMAF v0.6.1 compares the visible 1920 × 1080
input with the libdav1d decode. The 500-frame run had five keys, no
missing sensor IDs and 30.004 fps. The results are scene-specific.
The [measurement record](results.json) includes input and image hashes,
simulation results, score checks and a separate live preview run.

In the 177-frame preview run, median time from DMA completion to AV1
packet availability was **0.235 ms**. Median time to submitting the
preview to Jupyter was **11.94 ms**. These host measurements exclude
sensor readout, encoding, PCIe delivery and final screen presentation.
The diagnostic still transfers raw data over PCIe even with preview off.

See [RTL and decoder tests](tests/README.md) and [PCIe tests](paired/README.md)
for synthetic checks. Camera recordings, generated IP and images stay
outside version control.
