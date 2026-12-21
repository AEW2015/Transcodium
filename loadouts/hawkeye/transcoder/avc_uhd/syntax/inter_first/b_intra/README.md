# Original Sony B slice 3 intra handoff

The RTL replay starts at the original third VCL at MB7920 and reconstructs through MB7951 in both stall schedules. It decodes MB7931 as I_8×8 with luma modes 2, 2, 6, and 6, chroma DC mode 0, CBP 31, and QP 21. All 384 intra reconstruction samples match stock FFmpeg. The replay checks all 14 coefficient blocks, 32 causal west samples, and 64 committed edge samples. MB7932 reads the published west edge and resumes L1 decoding from the same CABAC state at bit 663. [Replay receipt](sony-b-intra.json)

The first row of slice 3 uses intra west samples reconstructed from MB7930. Top and top-right remain unavailable at this slice boundary. MB7932 sees its intra neighbor as present with no L1 motion and recovers quarter-luma MV (+12, −46) from the original MVD. The third-VCL replay uses one 189-byte original CABAC window through bit 1505. [Source checkpoints](sony-b-intra-source.json)

The continuous replay runs MB0–7951 on one RTL instance through both native slice restarts. Both stall schedules reproduce the sealed first two VCL logs byte for byte and reach the same intra and inter checkpoints in the third VCL. [Continuous replay receipt](sony-b-intra-continuous.json)

## Reproduce

Generate the [picture oracle and dispatch workspace](../b_dispatch/README.md) and the earlier raster and grid workspaces. The B test uses the shared intra entropy, luma, and chroma reconstruction workers and builds with one Verilator worker.

```sh
base=loadouts/hawkeye/transcoder/avc_uhd/syntax/inter_first/b_intra
python3 "$base/probe_b_intra.py" "$INTRA_ORACLE" "$PICTURE_ORACLE" \
  "$FIXTURE" "$HEADERS" "$PREFIX" --ffmpeg "$FFMPEG"
python3 "$base/test_sony_b_intra.py" "$INTRA_WORK" "$FIXTURE" "$HEADERS" \
  "$PREFIX" "$REFERENCE" "$INTRA_ORACLE" "$GRID_WORK" "$RASTER_WORK" \
  "$DISPATCH_WORK" --ffmpeg "$FFMPEG" --verilator "$VERILATOR"
```

Pass `--first-vcl-work "$SLICE_WORK"` to replay the first two slices before the third on the same RTL instance and check the sealed two-slice log.
