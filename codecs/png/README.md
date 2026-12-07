# Portable PNG encoder

`png_stream_encoder` accepts 8-bit grayscale, RGB or RGBA raster bytes on a
ready/valid interface. `CHANNELS` selects the component count. Each image
uses filter None or Sub and one fixed-Huffman DEFLATE block. `RUN_MATCH`
enables distance-one matches of up to 258 repeated bytes. The encoder emits
a zlib header and Adler-32 checksum, CRC-32 on every PNG chunk, and a sequence
of bounded IDAT chunks. The default buffer holds 1,024 compressed bytes.
See the [PNG specification](https://www.w3.org/TR/png-3/) and [RFC 1951](https://www.rfc-editor.org/rfc/rfc1951).

The [benchmark](../../benchmarks/streaming/png-rtl.json) verifies four
configurations and 30 image encodes with byte-exact FFmpeg decode. Python
independently checks chunk CRCs, zlib termination and each filtered row.
The fixtures cover narrow images, long runs, noise, RGB/RGBA/grayscale,
multi-IDAT output and backpressure.

| 1080p RGB case | Matches | Output bytes | Simulated cycles | FPS at assumed 200 MHz |
| --- | --- | ---: | ---: | ---: |
| Chart, None filter | Enabled | 6,638,996 | 25,287,179 | 7.91 |
| Chart, Sub filter | Disabled | 6,300,439 | 24,947,869 | 8.02 |
| Chart, Sub filter | Enabled | 445,574 | 13,519,333 | 14.79 |
| Noise, Sub filter, stalled | Enabled | 6,639,078 | 29,464,038 | 6.79 |

Generic synthesis of the RGB distance-one design uses 1,317 LUT6, 277
flip-flops and 8,192 logical memory bits. The literal-only RGB configuration
uses 1,299 LUT6 and 268 flip-flops with the same buffer. The comparison
captures the cost and compression benefit for these specific fixtures.
General LZ77 search, additional filters, interlace and dynamic Huffman are
outside this prototype.

```sh
python3 codecs/png/test.py --ffmpeg ffmpeg --yosys yosys --output png-rtl.json
```
