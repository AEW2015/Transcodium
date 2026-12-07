# Reversible 5/3 wavelet lifting

`wavelet53_lift` implements the forward and inverse integer 5/3 transform
for a line with zero origin and symmetric endpoints. The streaming interface
accepts two adjacent samples per handshake and emits low/high coefficients
in pairs. The inverse accepts low/high pairs and returns the original order.
An odd-length line ends with a single output sample. The core stores only
adjacent pairs and the previous detail coefficient. The reversible equations
and endpoint convention follow [ITU-T T.800](https://www.itu.int/rec/T-REC-T.800).

The [benchmark](../../benchmarks/streaming/wavelet53-rtl.json) compares signed
10-bit and 12-bit operation against independent integer arithmetic. It
checks width 1, 2, odd widths, the 65,535-sample descriptor limit, and
backpressure. Forward RTL coefficients also passed through a second axis
and both inverse RTL passes to reconstruct a 61×43 tile exactly. The test
harness supplies the transpose between passes.

| 10-bit RTL direction | 1080p luma pass cycles | Samples/cycle | FPS at assumed 200 MHz | Generic LUT6 | Generic flip-flops |
| --- | ---: | ---: | ---: | ---: | ---: |
| Forward | 1,040,040 | 1.994 | 192.30 | 329 | 86 |
| Inverse | 1,040,040 | 1.994 | 192.30 | 264 | 73 |

The throughput applies to one transform axis on one luma plane. JPEG 2000,
Motion JPEG 2000 and JPEG XS still need codec-specific subband scheduling,
storage, quantization, entropy coding and stream syntax around the kernel.

```sh
python3 codecs/primitives/test_wavelet53.py --yosys yosys --output wavelet53-rtl.json
```

## Huffman coding and word packing

`delta_huffman4` encodes up to four modulo-256 residual symbols at a time.
It supports the code-length tables and canonical symbol order used by the
[HuffYUV](../huffyuv/README.md) and [Ut Video](../ut-video/README.md) prototypes.
`msb_word_packer` queues right-aligned tokens, emits full 32-bit words, and
zero-pads the final word. Both codec benches cover the shared modules with
external decoder comparisons and seeded backpressure.
