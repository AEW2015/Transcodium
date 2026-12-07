# ProRes component coefficient decoder

The Agilex 5 board uses this decoder for the variable-length coefficients of one progressive ProRes slice component. The surrounding decoder supplies the parsed payload and performs inverse quantization, inverse transform, scan mapping and picture assembly. [Deployed SystemVerilog source](../../boards/agilex5/quartus/design/codec/prores_coefficients.sv) · [SMPTE RDD 36:2022, §7.1](https://pub.smpte.org/pub/rdd36/rdd36-2022.pdf)

## Streaming contract

- Submit a component on `start_valid && start_ready`. The supported `log2_blocks` values are 1 through 5 (2–32 blocks). Supply 1–4 valid bytes at the high end of each accepted 32-bit word, first bit in bit 31. Assert `in_last` on its final word.
- Each accepted `coeff_valid` event carries a sparse scan index and signed 16-bit value. The decoder emits all DC values, including zero, followed by nonzero AC values.
- The consumer can apply backpressure with `coeff_ready` and `done_ready`. Coefficients are provisional until the terminal handshake. Status 0 accepts the component. Status 1 rejects the block count, 2 the word byte count, 3 a malformed or truncated code, and 4 an out-of-range value or scan position. On error discard the component and stop supplying its remaining payload. Synchronous reset aborts a component.

## Run the regression

Run from the repository root with Python 3, Verilator 5, Make and a C++17 compiler. The test generates its input and builds the board decoder in a temporary directory.

```sh
python3 codecs/prores/tests/verify_coefficients.py
```

The Python encoder starts with known DC and sparse AC values. The C++ harness compares each coefficient and scan index against those input values, and checks the terminal status. It replays 75 deterministic cases with continuous handshakes, then with variable input word lengths and randomized stalls. Each mode expects 4,654 coefficient events. Cases exercise adaptive Rice and exponential codes, both signs, the final legal slot, overflows, malformed padding and reset while a coefficient is held.

## UHD frame decoder replay

The [frame benchmark](../../benchmarks/streaming/prores-frame-rtl.json)
reuses the Agilex 5 UHD frame decoder with a generic byte-addressed memory
model. It verifies two progressive 10-bit ProRes 422 Standard pictures,
one with seeded texture. All eight variant and memory combinations produced
the same samples as the independent FFmpeg decoder. Against the original
raster, luma PSNR was 49.05 dB on the chart and 43.07 dB on the texture frame.

| Memory response latency | Sink stalls | Serial FPS at assumed 200 MHz | Overlapped FPS at assumed 200 MHz |
| --- | --- | ---: | ---: |
| 1 cycle | None | 29.15 | 38.07 |
| 8 cycles | None | 26.92 | 37.33 |
| 8 cycles | Seeded | 24.44 | 35.51 |
| 32 cycles | Seeded | 11.27 | 22.75 |

Direct generic mapping uses 37,132 LUT6 for the serial core and 37,136 for
the overlapped core, both with 3,384 flip-flops and 147,432 logical memory
bits. The LUT estimates implement arithmetic in generic logic. The report
also records the 64 multiplier cells before mapping. FPS covers the decoder
and memory model with one outstanding request.

```sh
python3 codecs/prores/tests/benchmark_frames.py --ffmpeg ffmpeg --ffprobe ffprobe \
  --yosys yosys --output prores-frame-rtl.json
```
