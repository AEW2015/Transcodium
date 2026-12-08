# Sony native I-slice start

`avc_i_first_mb_entropy.sv` accepts the aligned RBSP header event and continuation bytes from the AVC framer. It starts arithmetic with the original nine-bit initialization value. Type, prediction modes, coded patterns, QP, I16 or I8 luma, and 4:2:0 chroma share one arithmetic decoder and context bank. The wrapper emits the real terminate bin after the final coefficient block. The default limit is one macroblock. With a higher limit, a zero bin allows the client to continue on the first slice row until the configured limit or the row boundary. The client then drains the remaining bytes before accepting a new slice. [Native pair comparison](../native_pair/README.md) The output header and coefficients use separate ready/valid handshakes.

The replay covered all 232 original Sony I-slice starts, including 143 Intra16 and 89 Intra8 macroblocks. It matched 5,107 coefficient blocks and 108,217 consumed bits through the 232 actual zero terminate bins. It checked arithmetic range and offset after initialization, QP, each coefficient block, and termination. Input gaps and output stalls preserved the matches, and a truncated slice recovered before the unchanged original sequence. [Native entropy receipt](sony-native-first-mb.json)

## Reproduce

Use the unmodified Sony MP4, the verified private Annex B fixture, the prior syntax replay's `original-i-slices.txt` and `original-i-residual-seams.json`, and unpacked FFmpeg 8.0 source. The script checks those checkpoint outputs against the native RTL. The DUT receives the original RBSP bytes and header metadata, and all observed arithmetic state comes from its own decoder. The runner keeps the full original slice vectors and build outputs in private scratch. [Original syntax replay](../README.md)

```sh
python3 loadouts/hawkeye/transcoder/avc_uhd/syntax/native_first/test_sony_native_first_mb.py \
  "$PRIVATE_NATIVE" "$CLIP" "$SONY_ANNEXB" "$QP_SEAMS" "$I_SYNTAX_VECTORS" "$FFMPEG_SOURCE_DIR" \
  --verilator "$VERILATOR"
```

The two-macroblock entropy replay retains QP and delta, block flags, and prediction modes across the first left-neighbor handoff. Reconstruction still needs the corresponding causal luma and chroma edges. After that join, extend traversal to the row above and check the complete UHD surface and actual slice boundaries. [Existing pixel comparisons](../../residual/README.md) · [Complete first-picture software reference](../../reference/README.md)
