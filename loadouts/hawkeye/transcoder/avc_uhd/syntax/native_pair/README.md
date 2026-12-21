# Sony continuous two-macroblock CABAC

The native I-slice entropy wrapper can read two consecutive macroblocks on the first slice row with `MAX_MACROBLOCKS=2`. It makes one CABAC start, decodes the first original terminate bin, and continues from that arithmetic state. The second macroblock inherits the first macroblock's QP, delta state, luma modes, transform size, coded patterns, and right-edge coded flags. Each `mb_terminate_valid` pulse identifies the actual arithmetic result for the current `mb_address` before the address advances. [Native entropy interface](../native_first/README.md)

The 232 original pairs cover all four Intra16 and Intra8 transitions. A pinned FFmpeg 8.0 decoder independently records original type, prediction modes, coded patterns, QP, QP delta, signed coefficient levels before inverse scaling, and the real terminate bins. A separate arithmetic replay checks the exact bit position, range, and offset at both post-QP boundaries, each residual block, and both terminate bins. Neither reference supplies a seed to the RTL. [Two-macroblock receipt](sony-native-pair.json)

## Reproduce

Use the unchanged Sony MP4, the verified private Annex B fixture, the previous syntax replay's two source metadata files, and the pinned FFmpeg 8.0 release source archive. The runner decodes the first two macroblocks in each native slice with its instrumented FFmpeg and stores all source and coefficient vectors in private scratch.

```sh
python3 loadouts/hawkeye/transcoder/avc_uhd/syntax/native_pair/test_sony_native_pair.py \
  "$PRIVATE_PAIR" "$CLIP" "$SONY_ANNEXB" "$QP_SEAMS" "$I_SYNTAX_VECTORS" "$FFMPEG_8_SOURCE_ARCHIVE" \
  --verilator "$VERILATOR"
```

The pair receipt covers entropy and metadata. Complete the pixel path by propagating the first macroblock's reconstructed right-edge Y, Cb, and Cr samples into the second. A full-picture replay also needs the previous macroblock row's metadata and pixels, actual slice ends, and a complete UHD I420 comparison. [Existing slice-start pixel comparisons](../../residual/README.md) · [Complete first-picture software reference](../../reference/README.md)
