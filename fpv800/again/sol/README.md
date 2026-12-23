# Padding-aware allocation for native 854×480 at 30 fps

The selected overlay is **mode 6**. Call `stage(rtl_directory, 6)` from
`again.sol.stage` on a private copy of the frozen F or H mix inside
`fpv800/again`. Only `last_stream.sv` changes. The resulting file is identical
for both architectures. The overlay requires AQ 15 and the 480p30 budget and
geometry. Every other profile keeps the original behavior. The price code in
frame ID bits 47–44 and gain code in bits 55–48 are unchanged. The selected
trials use gain 1, price 5 and AQ 15. There are no additional host operations.

The 896×512 coded canvas has 1,792 16×16 blocks. The 640 center blocks occupy
x=128–767 and y=128–383. Another 980 blocks include visible pixels outside the
center, including the partially visible right edge. The 172 blocks with x≥864
or y≥480 lie fully outside the crop.

| Allocation | Center | Visible outside center | Fully padded | Nominal total bytes |
| --- | ---: | ---: | ---: | ---: |
| Control | 9216 | 6023 | 6023 | 3133.969 |
| Mode 4 | 10560 | 6022 | 1024 | 3133.811 |
| Mode 6 | 12288 | 4894 | 1024 | 3133.928 |
| Mode 7 | 13312 | 4225 | 1024 | 3133.864 |

The increments are in 1/4096 byte units per block. Mode 6 shifts 480 bytes of
nominal credit to the center, 210 from padding and 270 from the rest of the
picture. The feedback circuit uses a cumulative target. A target increase
does not guarantee that the encoder will spend the extra credit. The 43-byte
padding reserve permits some syntax overhead. Padding blocks keep ordinary
prediction, motion signaling, entropy coding and LAST writes. They disable
residual retention through the existing level 15 path. The motion selector
continues to see the original pressure signal. The retained pressure schedule
and global limit do not prove a hard packet bound.

Mode 1 isolates residual suppression, mode 2 redirects credit to the outside
region, and mode 3 increases both visible increments proportionately. Mode 10
uses mode 4's schedule with the original residual decision. Mode 6 was
selected over mode 7 after the first 30 frames because mode 7's small VMAF
gain reduced flight 01 SSIM and cost additional bytes.

## Evidence and reproduction

Run these commands from `fpv800/again/sol`. The build uses the local
`cpnx-rtl-cosim:26.04` image without network access. No hardware is needed.
The read-only source clips come from the existing benchmark suite. Each trial
uses the first N frames of the full clips, starting at zero. All selection and
cross-checks reported here use N≤90.

```sh
taskset -c 0,1 bash build.sh sweep
bash run.sh --frames 3 0:5 4:5 6:5
bash run.sh --frames 30 0:5 1:5 2:5 3:5 4:5 5:5 6:5 7:5 10:5 11:5
bash run.sh --frames 90 6:5 7:5 4:5
taskset -c 0,1 bash build.sh 6
SOL_BUILD=6 bash run.sh --frames 30 6:5 6:3 6:8
python3 -B check.py 6
python3 -B report.py
python3 -B summary.py
```

The sweep wrapper passes a test selector through the unused upper budget
bits. The static build has no such connection. Both copy the frozen F codec
sources after validating their hashes. The static check compares F and H
staging, the corresponding CAD manifests when present, the full 30-frame
OBU hashes, uncropped decoder hashes, frame records and per-picture tables.
The F simulation uses the direct 96-word native block input with 64 DWORD
spacers. Its cycle counts exclude PCIe, the transport tail, camera and radio
delay. It neither models H's LPDDR4 timing nor establishes physical closure.

The encoder harness observes every dispatch and checks region membership,
target accumulation and suppression, the 144-column motion search and the
queued prediction at entropy acceptance. dav1d and libaom independently
decode the OBUs and agree on the uncropped output. Repacked LAST records
are checked against a rolling 128-bit value computed on every accepted
write. The check has the same limitations as other rolling checks.

The 854×480 visible output is upsampled by bicubic interpolation to compare
with the 1920×1080 source using VMAF, VMAF NEG and float SSIM. All byte
counts include AV1 packet headers. The paired reference uses the *same*
frame count for VMAF, including its end-of-sequence temporal feature.
For 90-frame comparisons it is the archived `next/sol/results/a15g1c5-90`
run. Short controls verify byte counts, cycles and LAST against that run.
Metrics and hashes are retained. Media are temporary and removed after each
decode. Causal cut selection can insert keyframes within the 90-frame period.

## Flight simulation results

| Prefix of each clip | Mode | VMAF | NEG | SSIM | kb/s | Max bytes | Max 30 frames |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 90 frames | Frozen F | 27.238 | 23.458 | .81093 | 689.66 | 3270 | 96969 |
| 90 frames | 4 | 28.485 | 24.457 | .81228 | 702.36 | 3306 | 98244 |
| 90 frames | 6 | 28.942 | 24.795 | .81021 | 705.23 | 3318 | 98665 |
| 90 frames | 7 | 29.172 | 24.946 | .80885 | 706.53 | 3330 | 98885 |

Mode 6 gained 1.652 and 1.757 VMAF on flights 01 and 02 respectively.
SSIM fell 0.00294 on flight 01 and rose 0.00150 on flight 02. The mean
cycle difference was +2.4 over 409,385 direct codec cycles. Average packet
size rose 64.9 bytes, which costs 0.65 ms on an ideal 800 kb/s payload
link. These results are from development prefixes. The largest mode 6
packet left only 15 bytes below the 3,333 byte limit. Hardware screening
of additional high-detail sequences remains important.

Mode 1, suppressing only the padded residuals, saved 2.48 bytes per picture
and changed VMAF by −0.041 on the paired 30-frame prefixes. Mode 4 gained
1.371 VMAF on that comparison, versus 1.396 for mode 10 with the same
allocation and ordinary residual retention. The improvement comes primarily
from **moving the cumulative target forward to visible blocks**. It would
be inaccurate to claim that 210 previously coded bytes were removed.

The static mode 6 Verilator build exactly matched the sweep build's OBU,
decoded reconstruction and per-frame records on both 30-frame prefixes.
All shared codec inputs were checked against the F and H CAD manifests.
The per-scene and paired tables in `results/` use a variant label such as
`6-p6c5-30` for static build 6, padding mode 6, motion price 5 and 30 frames.
`sweep` denotes the test-only selector build. Rerun `python3 -B report.py`
to verify all frame and rolling-window limits from the retained receipts.

At static mode 6 the host motion price was compared over 30 frames per
flight. Price 3 gave 20.264 VMAF, 17.572 NEG and .76341 SSIM. Price 5 gave
20.726, 17.799 and .76033. Price 8 gave 20.701, 17.839 and .75282. Keep 5
for the best paired VMAF with substantially better SSIM than 8.

Compiler outputs and generated source copies are intentionally omitted.
The retained source lists, binary digests, traces and scripts support
rebuilding the tests without storing raw or encoded video.
