# Motion inputs for AV1 and AV2

Run the commands in this note from
[`boards/scu200/source/camera/imx477`](../boards/scu200/source/camera/imx477).
All work is offline. Both sources use the same I420 layout, 3,133,440 bytes per
picture, with 8-bit Y at 1920×1088 followed by U and V at 960×544. Exclude
the bottom 8 luma and 4 chroma rows, all padded with 128, from quality scoring.

## Archived IMX477 inputs

Use the full **20261215-120312-816713** recording for a second 500-frame test.
It has the most sustained changes in this set. All three additional takes show
different hand movements over the same chart. Their AV1 profile metadata is
incomplete. Replay both codecs from the same raw file with a fresh keyframe.

| Paired capture folder | Frames and sensor IDs | Content | Mean absolute Y change | Pixels changing by ≥16 | Most active 96 frames and mean changed area |
|---|---|---|---:|---:|---:|
| 20261215-120312-816713 | 500, 6494–6993 | cam6, repeated close occlusions | 4.83 | 8.65% | 52–147, 13.31% |
| 20261215-114131-710152 | 500, 5149–5648 | cam6, hand clears and reenters | 3.86 | 6.62% | 241–336, 11.88% |
| 20261215-084854-035112 | 300, 92771–93070 | earlier cam3, chart then sweep | 4.37 | 7.92% | 87–182, 15.30% |
| 20261215-130317-112239 | 500, 7169–7668 | original cam6 motion baseline | 4.18 | 7.33% | 364–459, 9.88% |

All four inputs measured 30.0042 fps with consecutive IDs, matching raw
hashes and zero reported capture or pairing drops. DMA drop and raw overflow
counts are unavailable. All 1,800 raw hashes are distinct. Exclude duplicate
excerpts such as `build/dual-motion` (baseline frames 39–92) and tuning replays
under `ports/board.*/scene*` from the count of new captures.

The raw archives stay local. Set `ARCHIVE` to the AV1 camera project's
`build/paired-live` folder. This example verifies the frame IDs, raw hashes,
padding, AV1 packet lengths, PTS, sensor clock and counters. It writes
`motion.json` in a new directory without copying the pictures.

```sh
take=20261215-120312-816713
python3 verify/motion_inputs.py "build/motion-inputs/$take" --recording "$ARCHIVE/$take"
```

Use `$ARCHIVE/$take/reference.i420` for the whole test. Its SHA-256 digest is
`8d6be9d4d337eb24c103390e4d6a2e52ee5301c8eb5756dd0af94a1af87cfa15`.
For a short stress run, extract a raw window from zero-based frame 52.
The cut changes prediction history and may affect rate.

```sh
dd if="$ARCHIVE/$take/reference.i420" of="build/motion-inputs/$take/active.i420" \
   bs=3133440 skip=52 count=96 conv=excl status=none
```

## Portable generated sequence

[`motion_inputs.py`](../boards/scu200/source/camera/imx477/verify/motion_inputs.py)
requires NumPy. The optional `--sheet` flag uses OpenCV to render twelve
labeled thumbnails in `contact.jpg`. No image assets are needed.

```sh
python3 verify/motion_inputs.py build/motion-inputs/synthetic --sheet
sha256sum build/motion-inputs/synthetic/reference.i420
```

The generated `reference.i420` contains 96 pictures at nominal 30 fps,
300,810,240 bytes, BT.709 limited range. Two independent runs produced
identical bytes with SHA-256
`12a83b03359759bc23a1e4958da28ef0834c165e4f052fe757f559e020c6e435`.
The synthetic exposure change is independent of the physical ISP.

| Frames | Motion and texture | Mean absolute Y change | Pixels changing by ≥16 |
|---|---|---:|---:|
| 0–23 | Train moves 38 px/frame with 4–15 px vent patterns and a slanted checkerboard | 4.46 | 4.95% |
| 24–47 | Foreground posts move 56 px/frame against the train | 13.86 | 16.60% |
| 48–71 | Pan shifts skyline, rails and posts by 12, 36 and 72 px/frame | 23.45 | 30.97% |
| 72–95 | Gain falls to 88/256 and recovers, with ±4 codes of luma noise from PCG64 seed 477 during dimming | 7.61 | 8.41% |
| 0–95 | All 95 transitions | 12.43 | 15.34% |

## Interpreting the measurements

The script averages absolute luma changes and the fraction of visible pixels
changing by at least 16 codes across consecutive pictures. Each transition
belongs to the stage containing its second picture. The strongest 96-frame
window maximizes mean changed area over 95 internal transitions. Exposure
and noise can also increase these metrics. Score bitrate and VMAF separately.
