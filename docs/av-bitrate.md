# How much does the J31 bitrate vary?

For the revised Q128 inter profile see [AV2 hand-motion results](av2-motion.md).
The comparisons below use the earlier all-Q80 design.

**Both encoders running together on the SCU200** confirmed that AV2's
bitrate varies more on the static chart. The [cam8 notebook](../boards/scu200/source/camera/imx477/camera-av1-av2-live.ipynb)
shows both decoded views and live rate histories. See the
[build, timing and benchmark guide](../boards/scu200/source/camera/imx477/ports/dual/README.md).

## Simultaneous hardware measurement

These [physical results](../boards/scu200/source/camera/imx477/ports/dual/hardware.json)
use the final 32,768-word cam8 diagnostic. Both streams encoded IMX477
frames 5785–6284 at 30.004 fps with zero missing IDs. This is one
physical take with one shared raw reference. Full-run libdav1d and AVM
v1.0.0 decodes were scored on every visible 1920 × 1080 frame with
VMAF v0.6.1.

| Codec | Clip Mb/s | 30-frame Mb/s range | Rolling CV | Mean VMAF | Minimum VMAF |
|---|---:|---:|---:|---:|---:|
| AV1 | 2.809 | 2.673–3.005 | 3.10% | 93.472 | 92.822 |
| AV2 | 0.829 | 0.660–1.227 | 29.99% | 95.351 | 94.864 |

AV2 used 70.48% fewer bytes and gained 1.879 mean VMAF points on
this take. All 471 complete one-second windows used fewer AV2 bytes.
Both cores inserted keys at indices 0, 120, 240, 360 and 480. The
larger AV2 swings here come from the size difference between keys and
inters. An average AV2 key was 72,954 bytes and an inter 2,754 bytes
(26.5×). AV1 averaged 37,291 and 11,447 bytes (3.3×). A key stays in
the moving rate window for 30 frames, producing a one-second bump even
when the camera is still.

![One J31 chart take, both hardware encoders](dual-bitrate.svg)

**Color bars gave a different result.** During a 240-picture chart to
sensor bars transition and return, AV1 ranged from 0.065 to 3.281 Mb/s,
a much larger span than AV2 at 0.660 to 1.990. AV2 used fewer bytes
in 141 of 211 complete windows. Its VMAF dipped to 89.983 and 89.779 on
the two changed pictures. Each next picture was a key. The average
AV2 score was 95.359. See the [hardware guide](../boards/scu200/source/camera/imx477/ports/dual/README.md)
for excluded takes, buffered recording and score sampling.

These are two specific encoder configurations. Content and refresh
timing both matter on moving scenes. Standard VMAF can reward the
AV2 coefficient boost. On this same 500-frame take VMAF NEG placed
AV1 at 91.956 and AV2 at 91.242. See the [NEG comparison](av2-quality-replay.md)
and the full motion clip below.

## Earlier hardware and replay comparisons

**AV2 varied more on the static chart and the motion recording.** In six of
seven paired takes the AV2 encoder had both a wider peak-to-trough swing
in Mb/s and a higher relative standard deviation over one-second windows.
Color bars were the exception. These data describe the adaptive AV1
implementation and AV2 Q80 with [25 / 3 / 32](av2-quality-replay.md#operating-points).
The AV2 encoder uses a fixed quantizer with content-dependent residuals
and refresh timing. No feedback loop is trying to hold a target bitrate.
These observations apply to these two implementations and settings.

![Rolling bitrate. Static AV2 stays below AV1 with periodic keyframe bumps. Motion creates several AV2 peaks above AV1.](av-bitrate.svg)

The two panels have different vertical scales. Both show **30 complete
native packets per window** on the same nominal 30 fps clock. The chart
and motion clips each last 16.67 seconds. A window ending at picture 30
contains pictures 1–30.

## What drives the swings

* **Static chart, cam7.** Both encoders inserted five keys in exactly the
  same places. An AV2 key averaged 72,425 bytes, 26.3 times its mean
  inter packet. The AV1 ratio was 3.3. AV2 inter packets stayed between
  2,749 and 2,757 bytes. The distinction between key and inter accounts
  for over 99.99% of AV2 packet-size variance. AV2's one-second range
  was 0.660–1.218 Mb/s against 2.641–2.893 for AV1. AV2 had the larger
  swing, yet every one of the 471 aligned windows used fewer bytes.
* **Motion, cam6.** AV2 produced 39 keys and AV1 produced 19. Of the
  38 AV2 refreshes after startup, 33 followed inter tiles of at least
  32 KiB, which [requests a key on the next picture](../codecs/av2/rtl/av2_stream.sv).
  Keys consumed 18.28% of AV2 bytes and 4.78% of AV1 bytes. Inter
  packets alone still had relative standard deviations of 44.7% and
  29.3%, respectively. AV2 was smaller on 262 of 500 pictures but only
  198 of 471 windows. Its mean rate was 5.770 Mb/s against 5.620 for AV1.
  Relative to the original cam6 chart, mean rate rose 6.98× for AV2 and
  2.05× for AV1. These are two separate scenes.
* **Controlled transitions, cam7.** The exposure change and return each
  produced an AV2 inter packet above 60 kB followed by a key. For the
  switch to color bars and back the two largest AV2 packets were
  inters of 98,782 and 98,789 bytes. AV1 fell as low as 270 bytes per
  picture during the bars. Its rolling span reached 3.184 Mb/s, above
  AV2's 1.327 Mb/s. A large individual packet need not imply a large
  one-second swing.

## Matched inputs

The four **cam7** pairs use native [physical AV2 camera output](av2-hardware.md#quality-on-the-physical-camera)
and the calibrated adaptive AV1 C model on the same pixels. The three
**cam6** pairs use [archived adaptive AV1 hardware packets](av2-quality-replay.md)
and the [timed AV2 RTL replay](av2-rtl.md#replay-the-same-j31-recordings).
The two chart recordings are separate takes. The same holds for the
two high-gain recordings. No row combines cameras or exposures from
different takes. This comparison uses 2,160 matched picture pairs.

[The checker](../boards/scu200/source/camera/imx477/verify/av_bitrate.py)
recomputes ordered padded and visible I420 hashes for each input, then
verifies codec, packet count, timestamps, stream hashes and key indices.
For cam7 it checks the raw and encoded hash of every camera picture.
For cam6 it checks both concatenated native packet hashes and the
recorded timed RTL stream digest. The [machine-readable summary](../boards/scu200/source/camera/imx477/verify/av-bitrate.json)
includes the source hash for each pair and separate key and inter
distributions.

## Rolling rates

All rates are decimal Mb/s. Clip rate is total native bytes × 8 × 30
divided by picture count and one million. A window sums exactly 30
consecutive packets, advances by one and excludes partial windows.
The window mean can differ from the clip rate because the first and last
pictures appear in fewer windows. Span is max minus min before rounding.
SD is population standard deviation. CV is SD divided by the corresponding
mean as a percentage. P95 uses nearest rank. These rates include codec
headers and exclude IVF, raw capture and PCIe framing. They measure
encoded volume over picture time. The hardware's instantaneous byte
interface and host delivery times are separate measurements.

| Take | Frames | Codec | Clip | Min | Mean | P95 | Max | Span | SD | CV |
|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Chart · cam7 | 500 | AV1 | 2.726 | 2.641 | 2.714 | 2.871 | 2.893 | 0.252 | 0.084 | 3.1% |
| Chart · cam7 | 500 | AV2 | 0.827 | 0.660 | 0.791 | 1.218 | 1.218 | 0.559 | 0.237 | 29.9% |
| High gain · cam7 | 90 | AV1 | 2.166 | 2.103 | 2.124 | 2.132 | 2.241 | 0.138 | 0.018 | 0.8% |
| High gain · cam7 | 90 | AV2 | 0.801 | 0.660 | 0.667 | 0.660 | 1.083 | 0.424 | 0.054 | 8.1% |
| Exposure step · cam7 | 240 | AV1 | 2.583 | 2.106 | 2.537 | 2.952 | 3.069 | 0.963 | 0.306 | 12.1% |
| Exposure step · cam7 | 240 | AV2 | 0.969 | 0.660 | 0.934 | 1.680 | 1.680 | 1.020 | 0.427 | 45.7% |
| Color bars · cam7 | 240 | AV1 | 2.041 | 0.065 | 1.926 | 2.837 | 3.249 | 3.184 | 1.093 | 56.7% |
| Color bars · cam7 | 240 | AV2 | 1.001 | 0.660 | 0.971 | 1.986 | 1.986 | 1.327 | 0.501 | 51.6% |
| Chart · cam6 | 500 | AV1 | 2.739 | 2.632 | 2.728 | 2.880 | 2.908 | 0.275 | 0.080 | 2.9% |
| Chart · cam6 | 500 | AV2 | 0.827 | 0.660 | 0.791 | 1.216 | 1.216 | 0.556 | 0.236 | 29.8% |
| High gain · cam6 | 90 | AV1 | 2.143 | 2.084 | 2.101 | 2.111 | 2.224 | 0.140 | 0.018 | 0.9% |
| High gain · cam6 | 90 | AV2 | 0.801 | 0.660 | 0.667 | 0.660 | 1.082 | 0.422 | 0.054 | 8.0% |
| Motion · cam6 | 500 | AV1 | 5.620 | 2.663 | 5.685 | 6.832 | 7.288 | 4.624 | 1.033 | 18.2% |
| Motion · cam6 | 500 | AV2 | 5.770 | 0.660 | 5.895 | 7.490 | 7.974 | 7.314 | 1.384 | 23.5% |

## Native bytes per picture

One packet includes the complete temporal unit. Rare keys can exceed
P95 and pull the mean above it. For the variance calculation, sum
`count × (group mean − overall mean)²` over the key and inter groups
and divide by the total squared deviation of all packets. This describes
separation by packet type within each clip. It does not isolate the
causal effect of forcing a different key schedule.

| Take | Codec | Min | Mean | P95 | Max | SD | CV | Keys | Mean key | Mean inter | Inter CV |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Chart · cam7 | AV1 | 10,842 | 11,360 | 11,267 | 37,097 | 2,578 | 22.7% | 5 | 36,992 | 11,101 | 0.84% |
| Chart · cam7 | AV2 | 2,749 | 3,446 | 2,751 | 72,572 | 6,933 | 201.2% | 5 | 72,425 | 2,749 | 0.03% |
| High gain · cam7 | AV1 | 8,685 | 9,024 | 8,955 | 26,096 | 1,811 | 20.1% | 1 | 26,096 | 8,833 | 0.76% |
| High gain · cam7 | AV2 | 2,749 | 3,337 | 2,751 | 55,691 | 5,549 | 166.3% | 1 | 55,691 | 2,749 | 0.02% |
| Exposure step · cam7 | AV1 | 8,663 | 10,762 | 11,514 | 37,188 | 3,684 | 34.2% | 3 | 33,502 | 10,474 | 24.86% |
| Exposure step · cam7 | AV2 | 2,749 | 4,035 | 2,751 | 72,796 | 8,874 | 219.9% | 3 | 67,059 | 3,238 | 163.53% |
| Color bars · cam7 | AV1 | 270 | 8,505 | 11,479 | 60,916 | 7,316 | 86.0% | 3 | 25,619 | 8,288 | 82.84% |
| Color bars · cam7 | AV2 | 2,749 | 4,169 | 2,754 | 98,789 | 10,761 | 258.1% | 3 | 52,273 | 3,560 | 246.78% |
| Chart · cam6 | AV1 | 10,827 | 11,415 | 11,379 | 37,003 | 2,569 | 22.5% | 5 | 36,935 | 11,157 | 1.23% |
| Chart · cam6 | AV2 | 2,749 | 3,444 | 2,751 | 72,271 | 6,915 | 200.8% | 5 | 72,252 | 2,749 | 0.04% |
| High gain · cam6 | AV1 | 8,605 | 8,930 | 8,852 | 26,087 | 1,820 | 20.4% | 1 | 26,087 | 8,737 | 0.71% |
| High gain · cam6 | AV2 | 2,749 | 3,335 | 2,749 | 55,526 | 5,532 | 165.9% | 1 | 55,526 | 2,749 | 0.02% |
| Motion · cam6 | AV1 | 10,883 | 23,417 | 32,574 | 36,916 | 6,842 | 29.2% | 19 | 29,468 | 23,178 | 29.25% |
| Motion · cam6 | AV2 | 2,749 | 24,040 | 51,615 | 72,250 | 13,283 | 55.3% | 39 | 56,329 | 21,309 | 44.69% |

## Reproduce

Use the original local cam7 captures, including their `adaptive-av1`
directories, plus the [archived cam6 replay](av2-quality-replay.md#reproduce)
and the [timed simulation](av2-rtl.md#replay-the-same-j31-recordings).
The private recordings are excluded from Git. Use Python 3.11+ in
the camera directory and set `work` to the timed simulation directory
containing `sensor-chart`, `sensor-high_gain` and `sensor-motion`.

```bash
python3 -B verify/av_bitrate.py --cam7 build/paired-av2 \
    --archive build/ac-quality --rtl-prefix "$work/sensor" \
    --csv build/rates.csv --svg build/av-bitrate.svg > build/av-bitrate.json
diff -u verify/av-bitrate.json build/av-bitrate.json
```

The CSV pairs packets by zero-based index, with keys flagged separately
and rolling columns blank until index 29. Multiplying an individual
packet size by 0.00024 gives its equivalent Mb/s at 30 fps.
