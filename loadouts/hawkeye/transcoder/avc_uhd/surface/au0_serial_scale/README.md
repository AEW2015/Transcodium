# Sony AU0 live serial decode and 1080p NV12 downscale

The opt-in model feeds the original compressed Sony AU0 through the [live serial decoder and DDR write fence](../au0_serial_picture/README.md). The RTL fence launches the existing Sony 2×2 scaler. The scaler requests the UHD I420 data through the Bank A read interface. Its read responses come from the DDR scoreboard populated by this run's accepted decoder writes. The test forbids scaler reads and output before full-frame write retirement. [Existing Sony scaler model](../sony-i420-scale.json)

The scaler emits Y, Cb and Cr in planar order. The RTL NV12 placement module emits byte-addressed 32-bit writes. Y uses two bytes per placement. Cb and Cr fill alternating byte lanes in the same chroma words. This writes a complete NV12 raster without a chroma-plane RAM. The test sink applies the RTL offsets and byte enables to its modeled output memory. It checks every byte against the stock Sony picture reduced with the existing 2×2 checker and verifies the landed NV12 raster against the pinned AU0 1080p I420 hash after inverse layout conversion. [Prior exact Sony AU0 downscale](../sony-i420-slice-pipeline.json)

The joined replay matched all eight original positive terminations and the serial model's write fence cycle exactly. The scaler retired **48,600 read bursts** and **388,800 read beats**, with a peak of four bursts. The raster sink accepted **1,555,200 byte-strobed writes** covering **3,110,400 exact NV12 bytes**. The output SHA-256 is `40e73feed0e0311ca2c693910c510363b475bdc5f636a8424de785bcf1265e04`. [Exact joined receipt](sony-au0-serial-scale-live.json)

| Measured event | Model cycle |
| --- | ---: |
| Final decoder completion | 97,838,114 |
| Final UHD DDR B | 97,852,612 |
| UHD write fence and scaler launch | 97,852,615 |
| First scaler DDR read accepted | 97,852,617 |
| Final scaler DDR R | 99,985,594 |
| Final NV12 placement | 99,991,511 |
| NV12 completion | 99,991,512 |

The write fence finished **14,501 cycles** after the final decoder completion. The scaler and NV12 placement took **2,138,897 cycles** after the fence, or **17.111 ms** at an assumed 125 MHz.

The model covers compressed-input decode, full-frame write publication, scaler reread, fixed-point downscale and NV12 raster placement. The NV12 sink models landed addressed writes. Physical DDR and a downstream encoder sit outside this replay.

Use the same sealed native archive roots as the [serial AU0 model](../au0_serial_picture/README.md). The output directory must be new.

```sh
ionice -c3 nice -n 17 python3 replay_au0_serial_scale.py \
  "$PRIVATE_FFMPEG_REFERENCE" "$NATIVE_AU0_WORK" "$CONTEXT_WORK" "$BYPASS_WORK" \
  "$AU0_SERIAL_SCALE" --verilator "$VERILATOR"
```
