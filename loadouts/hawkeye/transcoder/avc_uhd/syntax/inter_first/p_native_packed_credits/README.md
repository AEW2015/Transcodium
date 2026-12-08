# Native Sony P replay with four ordered reference credits

The replay keeps the original Sony AU3 CABAC stream and reconstruction from the [native packed control](../p_native_packed_slice/README.md). It enables phase-selective reference taps and four read credits in the [aligned predictor](../qpel/qpel-p-reference-credits4-replay.json). The memory model returns beats in request order. The test compares the emitted I420 raster with the independent stock FFmpeg decode and checks the original CABAC arithmetic and positive terminator at every covered slice boundary.

The [first-slice receipt](sony-native-p-vcl0-credits4.json) covers the first 3,840 macroblocks. All three timing profiles consume the same original CABAC payload and match all 1,474,560 reconstructed samples. Each performs 205,708 aligned 32-byte reads for 6,582,656 payload bytes. The [prior packed control](../p_native_packed_slice/sony-native-p-vcl0-packed-reconstruction.json) issued 218,181 reads on this slice.

| Reference timing | Complete VCL0 model cycles | Peak pending beats |
| --- | ---: | ---: |
| Control timing, zero gaps | 3,313,774 | 1 |
| Control timing, three-cycle gaps | 4,276,578 | 1 |
| Ordered three-cycle-gap run with 9–13 cycle refills | 4,978,718 | 4 |

The [complete-picture receipt](sony-native-p-picture-credits4.json) covers all eight original VCLs on one RTL instance per timing profile. Each run matches all 32,400 macroblocks, eight original CABAC terminators and 12,441,600 output I420 bytes. The full UHD raster has SHA-256 `1da02c1fe49e2e4e2eb82ef7082312149b251b0ccc970968c49ea6cdb6454fd2`. Each profile issues 1,708,745 aligned beats carrying 54,679,840 reference bytes.

The 125 MHz and 32 picture/s comparison uses a 3,906,250-cycle UHD picture budget. The per-VCL rows sum the measured inter and intra work. The whole-picture row includes the ten measured setup and edge publication cycles.

| Zero-based VCL | Control, zero gaps | Control, three-cycle gaps | Ordered refills, three-cycle gaps |
| ---: | ---: | ---: | ---: |
| 0 | 3,313,770 | 4,276,574 | 4,978,714 |
| 1 | 3,372,301 | 4,457,929 | 5,204,301 |
| 2 | 3,579,578 | 4,611,670 | 5,309,822 |
| 3 | 3,719,434 | 4,786,845 | 5,428,461 |
| 4 | 3,729,083 | 4,821,272 | 5,495,276 |
| 5 | 3,302,565 | 4,384,683 | 5,182,795 |
| 6 | 3,323,925 | 4,369,588 | 5,074,604 |
| 7 | 3,189,410 | 4,252,268 | 4,976,828 |
| Whole picture | 27,530,076 | 35,960,839 | 41,650,811 |
| Multiple of the picture budget | 7.048 | 9.206 | 10.663 |

VCL 4 takes the most cycles under every profile. At 125 MHz, its measured work implies an ideal eight-instance ceiling of approximately 33.5, 25.9 and 22.7 pictures/s for the three profiles. That calculation assumes concurrent slices can each access the reference at the measured rate.

Use the same original fixture, header trace, Annex B prefix, AU0 reference and full stock trace as the native packed control. The recorded candidate predictor and receipt come from `8249313`. Pass a verified snapshot through `--predictor-sources` and `--predictor-receipt` to pin the exact dependencies.

```sh
python3 replay_native_p_packed_credits.py "$work" "$sony_fixture" "$headers" \
  "$initial_native_access_units" "$au0_i420" "$picture_oracle_work" \
  --slices 8 --ffmpeg "$ffmpeg" --verilator "$verilator"
```

`--slices 1` runs the first-slice comparison. Each command uses one compilation worker and one RTL instance per timing profile.
