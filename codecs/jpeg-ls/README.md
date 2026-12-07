# Portable JPEG-LS encoder

`jpegls_gray_encoder` emits a JPEG-LS codestream for a single 8-bit grayscale
plane in lossless mode (`NEAR=0`). It implements the default thresholds,
regular and run-interruption contexts, limited Golomb coding, and JPEG-LS
bit stuffing. Input is one visible sample per ready/valid handshake. A frame
descriptor gives width and height, with default maximum width 2048. Output
uses a byte-wide ready/valid interface with `byte_last` on the end marker.
The algorithm and markers follow [ITU-T T.87](https://www.itu.int/rec/T-REC-T.87).

The [benchmark report](../../benchmarks/streaming/jpegls-rtl.json) stores RTL
cycle counts, compressed size, and independent FFmpeg reconstruction hashes
for nine fixtures. The full-HD chart takes 8,296,152 cycles, or 24.11 FPS at
an assumed 200 MHz. The chart compresses to about 1.14 bits per pixel. With
the synthetic noise fixture and output backpressure, the run takes about the
same number of cycles and uses about 8.51 bits per pixel. Both decode exactly.
The small cases exercise restart between frames, narrow rasters, runs and
interruptions, entropy stuffing, and invalid descriptors.

Yosys reports the logical context and line memories separately from generic
LUT6 and flip-flop counts. The optional mapped replay compares seven short
codestreams with the RTL and records its gate result in the same report.
The recorded generic netlist fails bitstream equivalence at the column
fixture. The cycle and reconstruction results in the report come from RTL.
All FPS values are projections from simulated cycle counts. The scope is
one encoder lane, baseline grayscale, and default lossless presets.

```sh
python3 codecs/jpeg-ls/test.py --ffmpeg ffmpeg --yosys yosys --output jpegls-rtl.json
```
