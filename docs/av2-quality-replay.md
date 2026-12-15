# Rate and quality with luma AC coefficients

These are **offline replays** of archived J31 IMX477 captures. The AV1
column uses native bytes recorded from the adaptive cam6 FPGA. The AV2
columns use the [fixed-point AC model](../codecs/av2/model/ac_encoder.py).
The [RTL replay](av2-rtl.md) also reproduced all 1,102 selected-profile
packets and visible reconstructions on these inputs. The
[hardware report](av2-hardware.md) identifies what has been routed or
tested on a physical camera.

[Measurement summary and hashes](../boards/scu200/source/camera/imx477/verify/av2-quality.json) · [Equal-quality estimates](#equal-quality-estimates-on-the-archived-pairs) · [Equal-rate estimates](#equal-rate-estimates-on-12-frame-controls)

## Findings

**The selected AC operating point is 25 / 3 / 32.** On the 500-frame
chart it used 69.82% fewer bytes than AV1 and scored 2.090 points
higher on standard VMAF. The gain reverses on VMAF NEG, which discounts
enhancement. On motion this operating point uses more bits than AV1
and scores lower on both models.

In a separate chart control, keeping all 35 AC scan positions available
for unit magnitudes and leaving contrast unchanged used **0.839 Mb/s at
93.538 VMAF**. AV1 used **2.739 Mb/s at 93.448**. That is a 69.38%
reduction at slightly higher measured VMAF. The 0.091-point difference
is too small to establish a perceptual improvement. This result applies
to one scene and one AV1 setting.

The motion run remains difficult. At 5.770 Mb/s the boosted candidate
scored 96.421 against 96.867 at 5.620 Mb/s for AV1. It used 39 keys
against AV1's 19. The cost of frequent keys and large residuals makes
motion prediction and refresh timing the next things to test. The
12-frame splice is a deliberately abrupt change between two clips. Its
AV1 segment already starts with a key at the cut. Neither its bitrate
nor its response to that transition generalizes to a live cut.

## Operating points

All AV2 points use 16 × 16 luma DCT_DCT, the first 36 diagonal scan
positions including DC, Q index 80, chroma DC only and a fixed key
reference. The AC residual is relative to the last key at the same
location. Inter DC differences of magnitude at most 2 are suppressed.
The three numbers in each AV2 setting map directly to the replay's
`--point LIMIT AC_DEADZONE BOOST` arguments.

* **25 / 2 / 0** keeps unit-magnitude key coefficients in the first
  25 AC positions. It suppresses inter AC residuals of magnitude ≤2.
* **25 / 3 / 32** increases the inter AC threshold to 3. It adds
  `round(abs(level)/32)` to each source AC magnitude, saturating at 127
  and preserving the sign. This can enhance edges. The trial changes
  two parameters together.
* **35 / 2 / 0** retains unit magnitudes throughout the 35 AC positions,
  without enhancement. This isolates the effect of the key cutoff
  against 25 / 2 / 0 on the chart and high-gain clips.

The cutoff affects only unit magnitudes. Larger key coefficients occupy
one extra byte each in a 32,768-byte on-chip exception store. After it
fills, the model reduces further large coefficients to signed units for
both reconstruction and future predictions. None of these runs filled it.

Each row below uses identical ordered I420 input for both codecs.
Rate includes all native headers, keys and inter packets, computed as
`8 × native_bytes × 30 / frames / 1e6`. IVF and DMA framing and raw
reference data are excluded. P5 is the nearest-rank fifth percentile.
The high-gain clip uses 600 exposure lines and gain code 970. It does
not establish performance under controlled ambient low light.

| Scene | Frames | Codec or setting | Mb/s | VMAF | P5 | NEG | Keys | Peak bytes |
|---|---:|---|---:|---:|---:|---:|---:|---:|
| Chart | 500 | AV1 | 2.739 | 93.448 | 93.349 | 91.916 | 5 | 37,003 |
| Chart | 500 | 25 / 2 / 0 | 0.830 | 93.382 | 93.103 | 91.674 | 5 | 72,193 |
| Chart | 500 | 25 / 3 / 32 | 0.827 | 95.537 | 95.263 | 91.287 | 5 | 72,271 |
| Chart | 500 | 35 / 2 / 0 | 0.839 | 93.538 | 93.259 | 91.816 | 5 | 76,050 |
| Motion | 500 | AV1 | 5.620 | 96.867 | 93.406 | 95.541 | 19 | 36,916 |
| Motion | 500 | 25 / 2 / 0 | 5.862 | 95.742 | 91.859 | 93.963 | 49 | 72,169 |
| Motion | 500 | 25 / 3 / 32 | 5.770 | 96.421 | 92.278 | 92.846 | 39 | 72,250 |
| High gain | 90 | AV1 | 2.143 | 91.283 | 91.128 | 89.707 | 1 | 26,087 |
| High gain | 90 | 25 / 2 / 0 | 0.803 | 90.772 | 90.489 | 89.166 | 1 | 55,479 |
| High gain | 90 | 25 / 3 / 32 | 0.801 | 92.148 | 91.866 | 89.293 | 1 | 55,526 |
| High gain | 90 | 35 / 2 / 0 | 0.810 | 90.933 | 90.637 | 89.315 | 1 | 58,378 |
| Cut | 12 | AV1 | 5.013 | 95.659 | 92.756 | 94.476 | 2 | 36,898 |
| Cut | 12 | 25 / 2 / 0 | 6.667 | 95.328 | 93.110 | 93.993 | 3 | 72,181 |
| Cut | 12 | 25 / 3 / 32 | 6.068 | 96.017 | 92.916 | 92.690 | 2 | 72,265 |

Netflix's [No Enhancement Gain model](https://github.com/Netflix/vmaf/blob/master/resource/doc/models_v0.md#disabling-enhancement-gain-neg-mode)
discounts image enhancement when comparing encoders. NEG here uses a
second pass over the exact same decoded and reference files. Compare
NEG scores within that column. The standard VMAF gains from the boosted
trial on the chart and high-gain inputs do not persist against AV1
under NEG. The matched comparisons below use only measured brackets.

## Equal-quality estimates on the archived pairs

For each scene, use the measured cam6 AV1 mean VMAF as the target.
Interpolate AV2 bytes linearly between 25 / 2 / 0 and 25 / 3 / 32
only when those scores enclose the target. Divide the interpolated
byte count by the AV1 byte count to obtain the relative change.
The percentages below are estimates at equal standard VMAF. They
differ from the direct comparisons in the findings.

| Scene | AV1 target VMAF | AV1 Mb/s | AV2 VMAF interval | Estimated AV2 Mb/s | Rate change |
|---|---:|---:|---:|---:|---:|
| Chart, 500 frames | 93.448 | 2.73949 | 93.382–95.537 | 0.82950 | −69.72% |
| Motion, 500 frames | 96.867 | 5.62015 | 95.742–96.421 | Outside interval | — |
| High gain, 90 frames | 91.283 | 2.14308 | 90.772–92.148 | 0.80190 | −62.58% |
| Forced cut, 12 frames | 95.659 | 5.01328 | 95.328–96.017 | 6.37937 | +27.25% |

In all three interpolated cases, the boosted endpoint has both higher
VMAF and fewer bytes. These two endpoints differ in enhancement and
inter deadzone. The line between them is an illustrative numerical
comparison. No intermediate setting was encoded and the estimate does
not establish an achievable rate, a monotone curve or a BD-rate. The
cut compares against the stored AV1 splice with a key at frame 6. All
four AV1 NEG means exceed both corresponding 25-position AV2 NEG
means, so there is no equal-NEG interpolation.

## Equal-rate estimates on 12-frame controls

These **experimental software controls** compare the selected AV2
25 / 3 / 32 mode to the uniform Q80 AV1 C model. Each excerpt starts
with a key. All padded and visible input hashes matched the
[original AV1 sweep](av2-av1-sweep.md). The original AC48 through AC68
rates missed AV2 on all four clips. Additional uniform cutoff settings
extend the range while keeping the Q index, encoder code and input
fixed. The cut here runs both models continuously. AV1 chooses frame
7 for its second key. The 12-frame rates include a larger share of
key bytes than the full chart and high-gain runs.

| Scene | AV2 Mb/s | Uniform AV1 test rates, Mb/s | Estimated AV1 VMAF | AV2 VMAF | AV2 minus AV1 |
|---|---:|---|---:|---:|---:|
| Chart | 2.05024 | AC79 2.02518 to AC78 2.05756 | 92.433 | 95.472 | +3.039 |
| Motion | 7.03994 | AC40 and AC0 both 6.93620 | — | 97.243 | — |
| High gain | 1.71530 | AC79 1.71282 to AC78 1.73648 | 90.275 | 92.412 | +2.136 |
| Forced cut | 6.06792 | AC40 and AC0 both 5.85514 | — | 96.017 | — |

For chart and high gain, interpolate the AV1 scores between adjacent
AC79 and AC78 settings using native byte counts. Chart AV1 VMAF runs
from 92.41011 to 92.43967 and high gain from 90.27206 to 90.30434.
Applying the same weights to NEG gives **90.827 vs 91.387** on chart
(+0.560 for AV2) and **88.574 vs 89.472** on high gain (+0.897).
These controls use lower-rate uniform AV1 settings on short excerpts,
which explains why they answer a different question from the long
adaptive AV1 comparisons.

On motion and the cut, removing the additional inter AC cutoff with
AC0 leaves exactly the same AV1 packet bytes as AC40. The AC0 model
still uses quantization and a fixed scan limit. Both rates fall below
AV2. No score is extrapolated.

The rebuilt AV1 C oracle reproduced the original adaptive and shared
uniform IVF hashes on all four clips. Across the 16 control runs,
libdav1d matched all 192 full padded reconstructions. The three
contiguous adaptive clips also matched all 36 archived camera packets.
The two new settings per scene produced the same native hashes with
the archived and rebuilt C oracles. All four AV2 replays reproduced
the earlier AC stream hashes, and stock AVM matched every visible
sample in the 48 pictures.

## Validation

The [replay](../boards/scu200/source/camera/imx477/verify/av2_quality_replay.py)
checks the saved cam6 manifests and re-decodes the original AV1 packets
with libdav1d. It checks the padded 1920 × 1088 and cropped 1920 × 1080
input hashes, model version and frame count before comparing. The
[AVM v1.0.0 build](av2-spec.md#source-pins-and-reproduction) decodes each
AV2 stream continuously. SHA-256 comparisons cover the complete visible
I420 reconstruction of all 2,794 AV2 pictures across the ten settings
and scenes. After moving the forward transform into its shared module,
re-encoding the original two points gave byte-identical tiles and IVF
files on all 2,204 pictures. Both VMAF passes used CLI build
`17a67b2`, with `vmaf_v0.6.1` and `vmaf_v0.6.1neg`.

The [RTL inverse](../codecs/av2/rtl/av2_ac_inverse.sv) has eight parallel
multipliers. It computes the bottom and right sums for subsequent key
blocks. The 16-point integer kernels come from
[AV2 §7.15.2.1](https://av2.aomedia.org/v1.0.0/index.html#oned_matrix_transform_process).
The horizontal pass dequantizes each level by 49, rounds at shift 6 and
clips to signed 16 bits. The vertical pass rounds at shift 13 and adds
the 8-bit prediction. Clipping the final result to 0–255 also covers
the intermediate residual clip because the prediction is within 0–255.
Even and odd dot products give reflected samples by addition and
subtraction. The top and left predictors use the full neighboring sums,
with a single final rounding after averaging all available samples as
specified by [§7.13.2.10](https://av2.aomedia.org/v1.0.0/index.html#dc_intra_prediction_process).

In unit simulation, Verilator 5.032 returned both sums exactly 143 clocks
after start for 28,659 test blocks. The [stock AVM oracle](../codecs/av2/tools/check_ac_inverse.c)
matched all 7,336,704 samples of the [scalar model](../codecs/av2/model/ac_inverse.py).
Cases include all possible sums of one and two available edges, both
signs at each scan position from −127 through 127, all DC levels from
−666 through 666, dense blocks and intermediate saturation. The RTL test
also replaces inputs immediately after start and checks aborted operations.
These cycle counts describe the inverse unit alone.

## AC level check

The AC packetizer signals profile 0, **level 5.1 High**. The DC-only
[level-4.0 analysis](av2-spec.md#level-and-timing-bounds) does not cover
AC tiles. In AC mode the [stream controller](../codecs/av2/rtl/av2_stream.sv)
aborts an overlong tile and requires a fresh key. Its 389,998-byte
threshold plus one potentially held byte and the longest headers give
a conservative bound of 390,032 native bytes per completed picture.
At 30.004 fps that is 93.621 Mb/s rounded up, below the 160 Mb/s limit.
This cap can cause drops on pathological inputs. It gives no guarantee
of uninterrupted capture or a link's sustained throughput. The software
oracle does not impose this abort threshold. The replay table reports
the actual peak of each run.

[The AC level regression](../codecs/av2/verify/test_ac_level.py) enumerates
the escape lengths for both DC and AC. Counting the base, range and sign
decisions as well bounds a frame at 6,143,460 symbols. Under
[Annex A.4](https://av2.aomedia.org/v1.0.0/index.html#annex_a_levels),
the fastest decoding interval of 2,088,960 / 547,430,400 seconds allows
7,616,000 symbols and 979,200 compressed bytes. At this tier the sole
tile satisfies the same width and area factors as the DC profile. For
[Annex E](https://av2.aomedia.org/v1.0.0/index.html#resource_availability_mode)
the regression assumes external equal presentation intervals at 30 and
30.004 fps. It checks 480 maximum-size packets at each of four refresh
periods against a three-buffer decoder model. The checks apply to complete
packets with those assumptions.

## Reproduce

Use the [paired benchmark prerequisites](av2-host.md#reproduce-offline)
plus Verilator and a C compiler. From the repository root with `ARCHIVE`
set to the local cam6 archive root, run the following in Bash. Use new
output folders. The two long runs retain many gigabytes of input,
decoded output and raw scoring pairs. The original camera recordings
and generated media are excluded from version control.

```bash
set -euo pipefail
bash codecs/av2/tools/build-avm.sh
python3 -B codecs/av2/verify/test_ac_inverse.py --avm --rtl
python3 -B codecs/av2/verify/test_ac_level.py
cd boards/scu200/source/camera/imx477
chart="$ARCHIVE/paired-live/20261215-125925-656293"
moving="$ARCHIVE/paired-live/20261215-130317-112239"
dim="$ARCHIVE/experiments-su45/exposure.dZXUEe5D/dim"
replay=(python3 -B verify/av2_quality_replay.py)
three=(--point 25 2 0 --point 25 3 32 --point 35 2 0)
out=build/ac-quality
"${replay[@]}" "$out/chart" --scene chart --clip "$chart" 0 500 --jobs 2 "${three[@]}"
"${replay[@]}" "$out/motion" --scene motion --clip "$moving" 0 500 --jobs 2
"${replay[@]}" "$out/high_gain" --scene high_gain --clip "$dim" 0 90 --jobs 2 "${three[@]}"
"${replay[@]}" "$out/cut" --scene cut --clip "$chart" 0 6 --clip "$moving" 266 6 --jobs 2
for scene in chart motion high_gain cut; do
    "${replay[@]}" "$out/$scene" --neg-existing
done
```

Each scene retains `results.json` with input and decoder hashes, packet
sizes, key positions, scores and comparison details, plus `neg.json` for
the supplemental means. The point folders retain terminated tiles, a
complete AV02 IVF stream, per-frame metric logs and cropped I420 pairs.

### Rebuild the short uniform controls and the summary

Continue in the same camera directory. Supply the separate AV1
experiment tree in `AV1_PROJECT` as described in the
[AV1 sweep instructions](av2-av1-sweep.md#repeat-with-the-original-av1-experiment-tree).
Use the VMAF CLI with both `vmaf_v0.6.1` and `vmaf_v0.6.1neg` on PATH.
The [summary script](../boards/scu200/source/camera/imx477/verify/av2_quality_summary.py)
checks input and packet digests, computes the bounded interpolations
and scores NEG for the short controls. Native SHA-256 hashes cover
concatenated packet payloads only. A null estimate indicates that the
target fell outside the measured interval.

```bash
short=build/ac-short
control=build/ac-brackets
"${replay[@]}" "$short/chart" --scene chart --clip "$chart" 0 12 --point 25 3 32
"${replay[@]}" "$short/motion" --scene motion --clip "$moving" 266 12 --point 25 3 32
"${replay[@]}" "$short/dim" --scene dim --clip "$dim" 0 12 --point 25 3 32
"${replay[@]}" "$short/cut" --scene cut --clip "$chart" 0 6 --clip "$moving" 266 6 --point 25 3 32
for scene in chart motion dim cut; do
    src="$short/$scene"
    check=(--cam6 "$src/AV01.ivf")
    modes=(ac68 ac78 ac79)
    if [[ "$scene" == motion || "$scene" == cut ]]; then modes=(ac48 ac40 ac0); fi
    if [[ "$scene" == cut ]]; then check=(); fi
    python3 -B verify/av1_sweep.py "$AV1_PROJECT" "$src/reference.i420" \
        "$control/$scene" --rebuild "${check[@]}" --modes combined "${modes[@]}"
done
python3 -B verify/av2_quality_summary.py "$out" "$short" "$control" > build/ac-summary.json
diff -u verify/av2-quality.json build/ac-summary.json
```
