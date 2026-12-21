# Native Sony P slice with packed inter reconstruction

This replay feeds the complete original first P slice of Sony AU3 through the native CABAC controller. Its live output supplies motion, the quantizer and signed coefficient levels to the packed predictor and existing reconstruction worker. The original intra path reconstructs the four embedded I_8×8 macroblocks. Both schedules verify the CABAC checkpoints, motion, residual slots, prediction samples, reconstruction samples and intra edge publication against the existing stock controls.

The [receipt](sony-native-p-vcl0-packed-reconstruction.json) covers MB0 through MB3839. Both schedules accept all 23,170 source CABAC bytes and match the positive terminate bin at 185,357 bits, range 359 and offset 359. Each run checks 1,473,024 inter prediction samples and produces a 3840×256 I420 raster containing 1,474,560 exact stock bytes. This raster represents the first 16 macroblock rows of the UHD source picture. The two RTL rasters have SHA-256 `cc18c13038de32aa38bc3e25784282c723e42cb4534f73971678536226344931`.

| Simulation measure | Packed | Scalar control |
| --- | ---: | ---: |
| Inter cycles, zero gaps | 3,357,025 | 55,330,860 |
| Inter cycles, three-cycle gaps | 4,335,386 | 131,648,930 |
| Reference transactions per schedule | 218,181 | 25,814,016 |
| Reference payload bytes per schedule | 6,981,792 | 25,814,016 |

The comparison uses the [sealed scalar replay](../p_full_slice/sony-full-first-p-slice.json) of the identical slice and stall schedules. Both paths have 47,561 motion and 159,156 syntax context commits per run. These are model cycles and interface payload bytes.

Use the original Sony fixture, header trace, initial Annex B access units, original AU0 reference and stock oracle described in the [remaining-slice replay](../p_inter_luma4_remaining/README.md).

```sh
python3 replay_sony_native_p_packed_slice.py "$work" "$sony_fixture" "$headers" \
  "$initial_native_access_units" "$au0_i420" "$picture_oracle_work" \
  --ffmpeg "$ffmpeg" --verilator "$verilator"
```

The recorded replay used the [aligned-reference packed predictor](../p_packed_reconstruct/README.md) from `21a1884`. Pass its source directory through `--predictor-sources` and its receipt through `--predictor-receipt` to reproduce the compiled source hashes. The default uses the working repository’s predictor and receipt. The runner builds and replays with one worker.
