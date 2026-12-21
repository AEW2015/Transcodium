# Sony AU0 live serial decode to a fenced surface

The replay feeds the unchanged original Sony AU0 Annex B byte stream through one live framer, PPS parser, CABAC decoder and reconstruction path. The same decoder instance restarts at each accepted VCL header with no reset between slices. Its coordinate-tagged pixels and actual terminal status go to the matching writer in the [eight-slice picture fence](../au0_picture_fence/README.md). Only the final frame publication goes to the consumer. The earlier [live VCL1 replay](../au0_live_publication/README.md) supplies the unchanged decoder and slice-writer sources.

The checker verifies the original VCL RBSP hashes, both PPS matrices and chroma offsets, all macroblock arithmetic states and actual terminate bins, and the complete planar I420 surface. The write scoreboard compares every accepted 32-byte address and payload with stock I420, checks lane ownership and uniqueness, and supplies independently stalled AW, W and B service. It saves the surface from the accepted RTL writes. The reference samples and arithmetic vectors feed only the checker. [Original AU0 reference](../../reference/sony-first-i-picture.json)

The live replay consumed **2,227,972 original Annex B bytes**, matched all **32,400 macroblocks** and produced **12,441,600 stock-matching I420 bytes**. It retired **388,800 DDR writes and responses** with a peak of eight outstanding B. The decoder completed VCL8 at cycle **97,838,114**. The final B retired at **97,852,612** and the picture published at **97,852,615**. The serial schedule amounts to 782.821 ms per picture if clocked at 125 MHz. Physical timing and eight-decoder throughput remain unmeasured. [Exact live serial receipt](sony-au0-serial-picture-live.json)

From this directory, use the [native AU0 reproduction](../../syntax/native_picture/README.md#reproduce), [context handoff archives](../../syntax/native_picture/context_handoff/README.md#reproduce), and a fresh output directory. The runner checks the earlier receipt and compiler source hashes before accepting a new result.

```sh
ionice -c3 nice -n 17 python3 replay_au0_serial_picture.py \
  "$PRIVATE_FFMPEG_REFERENCE" "$NATIVE_AU0_WORK" "$CONTEXT_WORK" "$BYPASS_WORK" \
  "$AU0_SERIAL_LIVE" --verilator "$VERILATOR"
```
