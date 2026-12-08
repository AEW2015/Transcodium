# Native Sony P replay with four ordered reference credits

The replay keeps the original Sony AU3 CABAC stream and reconstruction from the [native packed control](../p_native_packed_slice/README.md). It enables phase-selective reference taps and four read credits in the [aligned predictor](../qpel/qpel-p-reference-credits4-replay.json). The memory model returns beats in request order. The test compares the emitted I420 raster with the independent stock FFmpeg decode and checks the original CABAC arithmetic and positive terminator at every covered slice boundary.

The [first-slice receipt](sony-native-p-vcl0-credits4.json) covers the first 3,840 macroblocks. All three timing profiles consume the same original CABAC payload and match all 1,474,560 reconstructed samples. Each performs 205,708 aligned 32-byte reads for 6,582,656 payload bytes. The [prior packed control](../p_native_packed_slice/sony-native-p-vcl0-packed-reconstruction.json) issued 218,181 reads on this slice.

| Reference timing | Complete VCL0 model cycles | Peak pending beats |
| --- | ---: | ---: |
| Prior control, zero gaps | 3,313,774 | 1 |
| Prior control, three-cycle gaps | 4,276,578 | 1 |
| Ordered three-cycle-gap run with 9–13 cycle refills | 4,978,718 | 4 |

The 125 MHz and 32 picture/s comparison uses a 3,906,250-cycle UHD picture budget. The first-slice result covers 256 of the 2160 luma rows. The model reports complete-picture cycles when all eight VCLs run.

Use the same original fixture, header trace, Annex B prefix, AU0 reference and full stock trace as the native packed control. The recorded candidate predictor and receipt come from `8249313`. Pass a verified snapshot through `--predictor-sources` and `--predictor-receipt` to pin the exact dependencies.

```sh
python3 replay_native_p_packed_credits.py "$work" "$sony_fixture" "$headers" \
  "$initial_native_access_units" "$au0_i420" "$picture_oracle_work" \
  --slices 8 --ffmpeg "$ffmpeg" --verilator "$verilator"
```

`--slices 1` runs the first-slice comparison. Each command uses one compilation worker and one RTL instance per timing profile.
