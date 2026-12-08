# Sony AU3 same-instance P picture replay

The replay uses the original eight Sony AU3 P slices and the original AU0 reference. One RTL instance accepts every native slice in picture order. Each start checks the initial CABAC offset, range, consumed bits and unavailable neighbors. Each slice checks its stock positive terminator, arithmetic state and full payload drain. The [per-slice receipts](../p_inter_luma4_remaining/README.md) provide independent controls.

The driver assembles I420 from accepted inter and intra output handshakes. Every 3840×2160 luma sample and both 1920×1080 chroma planes are written exactly once. The runner compares the complete raster and each plane with the independent stock FFmpeg decode. The private `sony-au3-gap-0.i420` and `sony-au3-gap-3.i420` files use contiguous Y, Cb and Cr byte planes. The receipt preserves the original presentation index, PTS, DTS and time base for the downstream scaler test.

Use the original fixture, source headers, initial access units and AU0 reference described in the [slice-restart instructions](../p_slice_restart/README.md). Prepare the common stock trace with [the remaining-slice probe](../p_inter_luma4_remaining/probe_p_remaining_slices.py), then use one compiler worker and one simulator at a time.

```sh
python3 test_sony_p_same_instance.py "$work" "$sony_fixture" "$headers" \
  "$initial_native_access_units" "$au0_i420" --oracle-work "$picture_oracle_work" \
  --ffmpeg "$ffmpeg" --verilator "$verilator"
```

`--phase prepare` builds the model and writes its private fixture manifest. `--phase replay` verifies those artifacts from the same work directory before running the two stalls. The compact vectors include each complete CABAC payload once at its original slice boundary. A per-schedule receipt and its verified I420 file are available as soon as that schedule finishes.

The [complete same-instance receipt](sony-p-same-instance-picture.json) records all 32,400 native macroblocks, eight starts and eight positive terminate bins per schedule. The [zero-gap](sony-p-same-instance-gap-0.json) and [three-cycle-gap](sony-p-same-instance-gap-3.json) RTL I420 outputs match all 12,441,600 stock FFmpeg bytes. Both have SHA-256 `1da02c1fe49e2e4e2eb82ef7082312149b251b0ccc970968c49ea6cdb6454fd2`. The source access unit is AU3 at display index 5 with PTS 5005 and DTS 2002 in a 1/30000 time base.
