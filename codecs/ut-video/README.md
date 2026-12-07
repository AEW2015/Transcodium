# Portable Ut Video slice encoder

`utvideo_slice_encoder` emits one left-predicted slice payload for progressive
8-bit Ut Video. It accepts up to four consecutive planar samples per cycle
and outputs little-endian 32-bit words. Each slice resets its predictor to
128 and maintains the predictor across row boundaries. The host writes the
per-plane tables and slice offsets and packages the payloads in a ULY2 AVI.
The supplied [test](test.py) demonstrates that contract for 4:2:2 YCbCr.
See the [Ut Video format notes](https://wiki.multimedia.cx/index.php/ULY2).

The [benchmark](../../benchmarks/streaming/ut-video-rtl.json) checks 18 exact
FFmpeg-decoded frames, including 1080p, multiple slices, odd heights and every
residual symbol. HuffYUV and Ut Video share the Huffman and word-packing
hardware. Ut Video selects descending symbol order within each code length.

| 1080p case | Uniform bytes | Short-delta bytes | Short-delta cycles | FPS at assumed 200 MHz |
| --- | ---: | ---: | ---: | ---: |
| Flat | 4,147,984 | 519,196 | 1,036,806 | 192.90 |
| Chart | 4,148,020 | 1,645,812 | 1,036,824 | 192.90 |
| Noise with stalls | 4,148,020 | 5,132,316 | 2,064,564 | 96.87 |

These cycle totals cover serial slice encoding on one core. Generic mapping
estimates 949 LUT6 for the uniform table and 1,350 for the short-delta table,
both with 123 flip-flops. The short-delta configuration has a 17-level
generic LUT path. The numbers exclude host framing, transport and timing closure.

```sh
python3 codecs/ut-video/test.py --ffmpeg ffmpeg --yosys yosys --output ut-video-rtl.json
```
