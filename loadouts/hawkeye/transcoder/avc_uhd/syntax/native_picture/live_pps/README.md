# Live Sony PPS metadata to original AU0 VCL1

The staged prefix parser exposes the first chroma QP offset and the first scaling-list bit position from each original PPS. It forwards the rest of the PPS through the existing Annex B continuation interface. A bounded 128-byte RBSP buffer supplies the existing RTL scaling-list parser and the second signed chroma QP offset reader. The loader publishes the selected intra matrices and both chroma offsets only after the complete PPS and trailing bits pass. The IDR decoder uses the bank selected by the actual slice PPS ID.

The original AU0 preamble carries two PPSs, both with Cb and Cr QP offsets of **+1** and **eight explicit scaling lists**. The positions below count from the first RBSP bit after the NAL header. The RTL replay checks every raster weight from both PPSs against the independent FFmpeg scaling-list hashes. VCL 1 selects PPS 3. [Independent scaling-list receipt](../../../scaling/result.json)

| PPS ID | RBSP bytes | Cb offset bit | First scaling-list flag | Cr offset bit | RBSP stop bit |
| --- | ---: | ---: | ---: | ---: | ---: |
| 2 | 100 | 14 | 22 | 792 | 795 |
| 3 | 109 | 16 | 24 | 864 | 867 |

Both schedules feed the original Annex B bytes and compare all **3,840 macroblocks**, **1,474,560** stock I420 bytes and the positive CABAC termination at MB3839, bit 2,114,005, range 254 and offset 255. The ready and three-cycle-gap replays finish at 11,458,261 and 11,647,337 model clocks. The live PPS path adds 1,871 and 1,432 clocks respectively over the prior live ingress replay. The fixture uses the expected metadata solely for comparisons. [Live PPS and VCL1 receipt](sony-au0-first-vcl-live-pps.json)

The missing-PPS and truncated-PPS replays reject the stream before VCL admission. The truncated VCL replay returns a decoder error after provisional blocks and produces no captured strip. The earlier captured-metadata replay remains independently reproducible. [Previous live ingress replay](../ingress_handoff/README.md)

The staged path covers the two original PPS IDs and complete first VCL in simulation. Consecutive pictures still need a reconstructed-surface fence and reference lifetime integration. AU0 throughput is tracked separately. [Current AU0 arithmetic measurements](../window_renorm/README.md)

```sh
ionice -c3 nice -n 19 python3 replay_live_pps.py "$PRIVATE_FFMPEG_REFERENCE" \
  "$NATIVE_AU0_WORK" "$CONTEXT_WORK" "$BYPASS_WORK" "$AU0_LIVE_PPS" \
  --verilator "$VERILATOR"
```

Use the private outputs from the [native AU0 reproduction](../README.md#reproduce) and the [context handoff reproduction](../context_handoff/README.md#reproduce). The runner checks the pinned sources and accepts a fresh output directory.
