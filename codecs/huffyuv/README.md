# Portable HuffYUV encoder

`huffyuv_yuv422_encoder` encodes progressive HuffYUV v2 with an 8-bit 4:2:2
raster and left prediction. Each input handshake carries two luma samples
and one sample for each chroma plane as `{Cr, Y1, Cb, Y0}`. The output is
word-aligned and uses HuffYUV's little-endian word order. A frame descriptor
supplies the number of pixel pairs. The host provides AVI packaging and the
Huffman length tables declared by the chosen RTL configuration. See the
[HuffYUV format description](https://wiki.multimedia.cx/index.php/HuffYUV).

Both the uniform and the short-delta Huffman tables reconstructed every
sample in 18 FFmpeg-decoded frames. The [report](../../benchmarks/streaming/huffyuv-rtl.json)
includes all residual symbols, odd frame heights, a three-frame AVI
sequence and stalled output. A small number of short codewords improves
compression on smooth pictures. The same table can expand noise.

| 1080p case | Uniform bytes | Short-delta bytes | Short-delta cycles | Short-delta FPS at assumed 200 MHz |
| --- | ---: | ---: | ---: | ---: |
| Flat | 4,147,200 | 518,404 | 1,036,803 | 192.90 |
| Chart | 4,147,200 | 1,104,436 | 1,036,803 | 192.90 |
| Noise with stalls | 4,147,200 | 5,131,240 | 1,996,329 | 100.18 |

Generic LUT6 mapping estimates 903 LUT6 for the uniform design and 1,476 for
the short-delta design. Both use 173 flip-flops. The longest LUT paths are 20
and 28 levels, so the clock scenarios are projections from the cycle counts.
Both configurations use the same entropy and word-packing modules as the
[Ut Video prototype](../ut-video/README.md).
The design covers left prediction and fixed signaled tables for progressive
4:2:2. Median prediction, interlace and encoder-trained tables are future work.

```sh
python3 codecs/huffyuv/test.py --ffmpeg ffmpeg --yosys yosys --output huffyuv-rtl.json
```
