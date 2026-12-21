# Native Sony P quarter-pel reconstruction

Sony AU 3 macroblocks 0, 1 and 2 reconstruct from one uninterrupted 34-byte original CABAC window. For macroblock 2, the two decoded 8×16 partitions drive quarter-pel luma interpolation independently against the same L0 AU 0 reference. The joined replay continues through CBP 29, the 8×8 transform, QP 18 and 14 residual block records. The zero terminate bin leaves the original stream at 268 bits, range 478 and offset 209. [Joined quarter-pel receipt](sony-p-split-qpel-reconstruction.json) · [Sealed split-motion proof](../split/sony-p-split-motion.json)

| Macroblock 2 partition | Signed MVD | Final motion in quarter-luma units | Luma phase |
| --- | --- | --- | --- |
| Left 8×16 | (−21, −8) | (−43, +18) | (1, 2) |
| Right 8×16 | (+6, −9) | (−37, +9) | (3, 1) |

Both stall schedules match 1,152 predicted and 1,152 reconstructed Y, Cb and Cr samples, including all 384 reconstructed samples of the split macroblock against the unmodified FFmpeg decode. The driver verifies all 7,424 split macroblock reference requests against the expected tap coordinates, plane and reference handle. Independent directed prediction tests exercise all 16 luma phases at the top left and bottom right of the verified AU 0 surface, including request and output stalls.

The simulation covers three macroblocks of the original P slice. Full inter pictures, Arria 10 timing, and sustained output throughput remain open.

## Reproduce

First run the [split-motion replay](../split/README.md) to create the verified private vectors. Use that replay's scratch directory and the original fixture and I420 reference.

```sh
python3 loadouts/hawkeye/transcoder/avc_uhd/syntax/inter_first/qpel/test_sony_p_split_qpel.py \
  "$SCRATCH/p-qpel" "$SCRATCH/p-split" "$SCRATCH/sony" \
  "$SCRATCH/inter/private-au0-reference.i420" --verilator "$VERILATOR"
```

The joined and standalone predictor Verilator builds both use one compilation worker.

## Four adjacent luma predictions

The two-stage `avc_uhd_qpel_luma4` datapath accepts a 6×9 edge-clamped reference window and produces four adjacent samples. Its first stage computes each lane’s horizontal six-tap sums and shares neighboring vertical six-tap sums. The second stage rounds the diagonal half samples and combines the appropriate half or integer samples for each quarter-pixel phase. The replay checked all 16 phases across 2,048 deterministic windows, including constant, impulse, clipping and random cases. The two handshake schedules matched 131,072 reference samples each. The unstalled run took 32,770 cycles for 32,768 groups. [Four-lane verification](qpel-luma4-replay.json)

```sh
qt=loadouts/hawkeye/transcoder/avc_uhd/syntax/inter_first/qpel
"$VERILATOR" --cc --exe --build -j 1 --Wall --top-module avc_uhd_qpel_luma4 \
  --Mdir "$QPEL_MODEL" "$qt/avc_uhd_qpel_luma4.sv" "$PWD/$qt/qpel_luma4_tb.cpp"
"$QPEL_MODEL/Vavc_uhd_qpel_luma4"
```

The result covers arithmetic and streaming handshakes with reference windows available. Integrate the packed reference-window reader and row reuse, then measure its delivery to the luma and chroma reconstruction paths on original slices.

## Four adjacent chroma predictions

The chroma datapath accepts two rows of five edge-clamped values from either chroma plane. The first stage computes the horizontal eighth-pixel weighted sum. The second applies the vertical weight and rounds once at the final sample, as the scalar predictor does. It accepts one group per cycle when its two-stage pipeline can advance.

Both stall schedules matched **262,144** samples over all 64 phases in the directed test and **4,352** independent stock Cb and Cr predictions from 34 macroblocks of original Sony AU3. The source windows include 48 aligned groups with edge replication and use the pinned original AU0 reference. The native run took 1,090 unstalled cycles for 1,088 groups. The RTL test receives the complete reference window from the harness. [Chroma replay receipt](qpel-chroma4-replay.json)

Build the native input and oracle using the [complete Sony P replay](../p_inter_luma4_remaining/README.md), then run with an independent stock FFmpeg.

```sh
qt=loadouts/hawkeye/transcoder/avc_uhd/syntax/inter_first/qpel
python3 "$qt/replay_chroma4.py" "$FRESH_WORK" "$FIXTURE" "$PREFIX" "$REFERENCE" "$PICTURE_ORACLE" \
  --ffmpeg "$FFMPEG" --verilator "$VERILATOR"
```

## Joined P motion requests and pixel prediction

The group generator converts native macroblock motion to signed reference anchors, using quarter-pixel luma and eighth-pixel chroma phases. It emits 64 luma, 16 Cb, and 16 Cr groups in raster order. The next macroblock can start as its predecessor's last request retires. An unsupported unaligned origin retires a terminal error before any reference fetch.

The joined test connects the generator to both four-sample arithmetic pipelines with ordered retirement under backpressure. It matches **13,440 stock Y, Cb and Cr predictions** across 35 original AU3 macroblocks, including 16×16, 16×8, 8×16 and 8×8 P partitions and P-skip. With windows available at request, 3,360 groups take 3,363 cycles through the arithmetic. The testbench supplies the clamped windows from the pinned AU0 reference. [Joined prediction receipt](qpel-p-group-replay.json)

```sh
python3 "$qt/replay_p_groups.py" "$FRESH_GROUP_WORK" "$FIXTURE" "$PREFIX" "$REFERENCE" "$PICTURE_ORACLE" \
  --ffmpeg "$FFMPEG" --verilator "$VERILATOR"
```

## Joined reads from the packed reference port

The joined predictor now requests aligned 32-byte beats tagged by reference handle and plane. A six-row luma window and a two-row chroma window share the ordered read port. The reader reuses overlapping rows, separates the Cb and Cr cache tags, and permits invalidation after the last output retires. A failed fetch cancels remaining requests for the macroblock and retires one terminal error.

On the same 35 macroblocks, both memory schedules matched all **13,440** stock predictions and issued **1,215 luma, 502 Cb, and 502 Cr beats**. The complete replay took 7,904 model cycles with a one-cycle memory response and 12,890 with request, response and output stalls. The retry after a failed reference read and the replay after cache invalidation both reproduced the directed fractional macroblock with the same aligned reads. These measurements include request, interpolation and output handshakes on the selected macroblocks. [Packed reference replay](qpel-p-reference-beats-replay.json)

```sh
python3 "$qt/replay_p_groups.py" "$FRESH_BEAT_WORK" "$FIXTURE" "$PREFIX" "$REFERENCE" "$PICTURE_ORACLE" \
  --ffmpeg "$FFMPEG" --verilator "$VERILATOR" --memory-beats
```

The phase-selective variant omits rows and columns unused by the current H.264 interpolation phase. On the same native macroblocks, it matched all stock samples and reduced traffic from 2,219 to 2,047 aligned beats, a 7.8% reduction. The one-cycle and stalled runs completed in 7,560 and 12,213 cycles. Failure, retry and drained invalidation also passed. Use `--memory-beats --selective-taps` with the same command. [Phase-selective replay](qpel-p-reference-selective-replay.json)

The four-credit variant matched the same stock pixels and beat counts through the ordered reference port. It completed in 7,023 cycles with one-cycle memory and 10,992 cycles with stalls. The directed fault had four outstanding luma beats, which drained before one terminal error. Its retry and replay after invalidation matched the same fractional macroblock. Use `--memory-beats --selective-taps --outstanding 4` to run the variant. [Four-credit reference replay](qpel-p-reference-credits4-replay.json)
