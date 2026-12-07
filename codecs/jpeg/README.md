# Baseline JPEG and MJPEG RTL

`jpeg_gray_encoder` emits a complete baseline sequential JPEG for one
8-bit grayscale component. Consecutive complete images form the tested
MJPEG elementary stream. The header declares one flat quantization table
with a step of 2 raised to `quant_shift` and two canonical Huffman tables.
The encoder resets its DC predictor at each image and byte-stuffs the
entropy scan. [JPEG 1 specification](https://www.itu.int/itu-t/recommendations/rec.aspx?id=2633&lang=en)

After a descriptor handshake, supply padded 8×8 blocks in image raster
order and pixels in row-major order inside each block. At a partial right
or bottom edge, the fixture repeats the closest visible sample. SOF0
retains the visible dimensions. `byte_last` marks the EOI byte. Both the
input sample and byte output use ready/valid handshakes.

`jpeg_dct8x8` is a separable fixed-point transform and quantizer. It uses
Q10 cosine coefficients and nearest rounding. `MAC_LANES` selects 1, 2,
4, or 8 parallel multiply-accumulate terms within each dot product. The
module accepts one padded grayscale block and emits quantized coefficients
in zigzag order. `jpeg_entropy_bytes` accepts bounded right-aligned bit
chunks and inserts the JPEG escape byte. These modules use portable
SystemVerilog without device constraints or vendor IP.

## Measured results

Verilator and stock FFmpeg passed eight fixture groups for each of the
1-, 4- and 8-MAC versions. All three configurations emitted identical
codestreams, including the three-image MJPEG stream. The test also
exercises odd dimensions, source and sink stalls, zero-width rejection,
and continuous image boundaries. [Machine-readable evidence](../../benchmarks/streaming/jpeg-rtl.json)

| 1920×1080 synthetic grayscale, quantization step 4 | Generic LUT6 | FF bits | Cycles per image | FPS at assumed 200 MHz |
| --- | ---: | ---: | ---: | ---: |
| 1 MAC lane | 2,679 | 2,266 | 38,328,445 | 5.22 |
| 4 MAC lanes | 3,746 | 2,264 | 13,445,245 | 14.88 |
| 8 MAC lanes | 4,811 | 2,242 | 9,298,045 | 21.51 |

The HD image is 1,260,903 bytes and measures 49.87 dB PSNR and 0.99939 SSIM
against its grayscale source. On the same 128×96 chart, quantization steps
1, 8, and 32 produced 9,297, 7,085, and 4,793 bytes, with 57.72, 44.07,
and 32.85 dB PSNR respectively. Generic mapping excludes a device-specific
DSP or RAM mapping and routed timing.

```sh
python3 codecs/jpeg/test.py --yosys yosys --output jpeg-rtl.json
```

Use `--quick` to omit the full-HD case. Windows MSYS2 and YoWASP options
are described in the [streaming benchmark guide](../../streaming/README.md).
