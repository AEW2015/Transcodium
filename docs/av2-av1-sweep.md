# AV1 control sweep on the AV2 inputs

This historical comparison covers layout 2. See the [current AC results](av2-quality-replay.md) for layout 3.

**The DC-only AV2 model trails the AV1 model by an estimated 76–86 mean VMAF points at matched rates** on these four 12-picture excerpts. The clips are too short for steady-state rates. All include an initial key. The two codecs' tested VMAF ranges are disjoint, so these data support neither a BD-rate result nor a bitrate saving at equivalent quality.

## Measured software outputs

The [AV1 results](../boards/scu200/source/camera/imx477/verify/av1-sweep.json) cover the same ordered samples as the [AV2 excerpts](av2-host.md#operating-points-on-12-frame-excerpts). SHA-256 matched for both padded and visible inputs on each excerpt. Entries give native Mb/s at a nominal 30 fps, including headers and excluding IVF and transport, followed by mean VMAF v0.6.1 on the visible 1920 × 1080 I420 crop.

| Input | AV1 adaptive | AV1 AC48 | AV1 AC56 | AV1 AC64 | AV1 AC68 |
|---|---:|---:|---:|---:|---:|
| Chart | 3.140 / 93.347 | 3.963 / 93.577 | 3.207 / 93.292 | 2.657 / 92.939 | 2.438 / 92.751 |
| Changing | 6.180 / 98.193 | 6.724 / 98.336 | 6.296 / 98.178 | 5.972 / 97.973 | 5.830 / 97.842 |
| High gain | 2.431 / 91.263 | 3.134 / 91.719 | 2.565 / 91.302 | 2.169 / 90.881 | 2.013 / 90.685 |
| Forced cut | 4.978 / 95.675 | 5.595 / 95.881 | 5.062 / 95.648 | 4.672 / 95.377 | 4.506 / 95.236 |

The single-tile Q80 AV1 C model selects a per-block inter luma AC cutoff of 48, 56 or 64 in adaptive mode. Uniform modes fix that cutoff and use a 30-frame refresh limit. AC68 is an additional software setting outside the adaptive set. All AV1 modes used keys at index 0 and, for the cut only, index 7. The stored AV1 splice instead starts a new segment at index 6. Re-encoding the splice continuously lets each encoder decide when to refresh. The AV2 D0 model used an additional key at index 5 on the changing excerpt.

The three contiguous adaptive runs reproduced **36 of 36 archived cam6 hardware packets** byte for byte. Across the 20 model runs, libdav1d matched all 240 complete 1920 × 1088 reconstructions. The largest reported AV1 compressed reference occupied 75,436 bytes within the 90,112-byte budget. These uniform profiles have no hardware timing or utilization measurements.

## Equal-rate estimates

AV2 D0 uses Q80 with inter deadzone zero. D2 remains the default. For each measured AV2 D0 rate, linearly interpolate mean VMAF between adjacent measured **uniform AV1** points in Mb/s. D0 has an AV1 bracket for every scene. The interpolation estimates an AV1 score between actual encodes and involves no extrapolation.

| Input | Mb/s | AV1 bracket | Estimated AV1 | Measured AV2 D0 | AV2 minus AV1 |
|---|---:|---|---:|---:|---:|
| Chart | 2.62956 | AC64–68 | 92.916 | 6.617 | −86.299 |
| Changing | 6.54906 | AC48–56 | 98.271 | 17.962 | −80.309 |
| High gain | 2.52702 | AC56–64 | 91.262 | 15.160 | −76.102 |
| Forced cut | 4.93054 | AC56–64 | 95.557 | 12.810 | −82.747 |

## Repeat with the original AV1 experiment tree

First create the four 12-picture [replay directories](av2-host.md#reproduce-offline). Use Python 3.11+, FFmpeg with libdav1d, and the VMAF CLI on PATH. Set `AV1_PROJECT` to the separate local `scu-imx477-av1` experiment tree containing `ports/su45/experiments/control/run.py`, its Q80 C source generator and built libaom dependencies. That private experiment tree and sensor recordings are excluded from this repository. The [driver](../boards/scu200/source/camera/imx477/verify/av1_sweep.py) uses the supplied replay inputs directly. The older experiment's default chart is a different recording.

Run from `boards/scu200/source/camera/imx477` with new output directories.

```bash
for scene in chart motion dim cut; do
    src="build/av2-${scene}12"
    check=(--cam6 "$src/AV01.ivf")
    if [[ "$scene" == cut ]]; then
        src=build/av2-cut
        check=()
    fi
    python3 -B verify/av1_sweep.py "$AV1_PROJECT" "$src/reference.i420" \
        "build/av1-grid/$scene" "${check[@]}" --rebuild \
        --modes combined ac48 ac56 ac64 ac68 || exit 1
done
```

Each output directory contains `report.json`, the generated oracle, the visible reference and one IVF, decode and score file per profile. The saved results include the rebuilt source and binary digests. Repeating all 20 runs with the archived binary under `build/experiments-su45/quality/combined` (omit `--rebuild`) produced identical IVF hashes and scores.
