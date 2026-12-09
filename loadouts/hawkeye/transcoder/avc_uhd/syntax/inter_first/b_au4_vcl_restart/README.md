# Native Sony AU4 reconstruction across all eight VCLs

The [complete original picture replay](#complete-original-au4-picture) checks all 32,400 macroblocks in one decoder instance and matches the independent stock 3840×2160 I420 picture under two stall schedules.

## First two original VCLs

One decoder instance accepts the two original slices in order. The replay compares the full first-slice macroblock and CABAC trace to the [sealed first-VCL replay](../b_au4_first_vcl/README.md), including its positive termination at MB3839. The same instance accepts the second slice at picture address MB3840 with zero CABAC context updates, 9 bits read, range 510 and offset 476. The top neighbor stays unavailable for the first row of the new slice. MB3840 decodes a coded L0 16×16 partition with motion (-6, 25) in quarter-pel units, coded block pattern 13, an 8×8 transform, and luma QP26 after the slice starts at QP25. MB3841 uses left-only spatial Direct. MB4080 starts the second row and uses the retained above and above-right vectors from the new slice.

The second VCL uses 8,197 original CABAC bytes. Its positive terminate at MB7919 occurs at bit 65,572, range 432 and offset 433. The stock source contains 1,755 coded 16×16, 94 coded 16×8, 67 coded 8×16, 1,264 coded Direct and 900 B-skip macroblocks in this slice. [Stock second-VCL source oracle](sony-b-au4-vcl2-source.json)

The replay writes accepted Y, Cb and Cr samples for both slices as a 3840×528 I420 strip. It compares the entire strip to the stock-matched first slice and an independent stock FFmpeg decode of the second. Inter reference pixels come from the pinned AU0 RTL capture. Co-located AU3 motion comes from the instrumented source decode.

Both schedules matched all 3,041,280 I420 bytes across 7,920 macroblocks. The second slice provided 2,042 matching raster Direct candidate records, including eight above-left fallbacks, and issued 28,263,616 scalar reference sample reads in each schedule. The three-cycle schedule stalled headers, coefficients, terminate events and reconstructed pixels. [RTL replay receipt](sony-b-au4-vcl-restart-rtl.json)

| Stall schedule | Joined model cycles | Model cycles after the first VCL |
| --- | ---: | ---: |
| Zero gaps | 114,382,960 | 60,242,235 |
| Three-cycle gaps | 272,690,014 | 143,795,768 |

## Extend the original B-picture replay

The [extension source receipt](sony-b-au4-au5-extension-source.json) checks the unchanged Sony packets against the [sealed source audit](../b_two_reference_source/README.md). It verifies every original AU4 and AU5 VCL trace digest and stock FFmpeg I420 picture hash. Each checkpoint contains CABAC state, motion, and hashes of the visible Y, Cb and Cr samples for that macroblock. `cell_mask` uses the source trace's 0–15 luma motion-cell indices.

| Native picture | VCL (one-based) | Macroblock | Directed check |
| --- | ---: | ---: | --- |
| AU4 | 3 | 7,920 | Restart and L0 with coded 8×8 residual |
| AU4 | 3 | 10,922 | First coded inter 4×4 luma residual |
| AU4 | 4 | 13,806 | First coded 8×8 partition grid |
| AU4 | 5 | 16,327 | First intra 8×8 |
| AU4 | 7 | 27,572 | First actual L1 reads from AU3 |
| AU5 | 1, 2 | 0, 3,840 | Both starts actually use L1 |

The sparse packed replay covers all eight original AU4 slices. The AU5 landmarks remain source checkpoints for the next joined RTL replay.

At 125 MHz and 32 pictures/s the budget is 3,906,250 cycles. The current scalar VCL 2 replay would need an average 7.24 reference samples per cycle to serve its observed traffic if one lane handled that slice and the request count stayed fixed. Use the [exact packed AU3 reference gather](../p_native_packed_sparse_residual/README.md) as the starting point for a packed AU4 replay. Measure inter and intra paths separately. The longest [AU0 I-picture CABAC slice](../../native_picture/context_handoff/README.md) still takes 12,418,765 cycles under stalled input in the model.

## Reproduce

Prepare private input fixtures and the generated work directories using the [first-VCL instructions](../b_au4_first_vcl/README.md). Keep the earlier generated RTL work directories beside the first-VCL work directory. Use fresh directories for this source oracle and replay. Compilation uses one worker and starts with at least 18 GiB of available memory. The default runs both schedules in sequence. Use `--gaps 0` or `--gaps 3` for one schedule. The accepted raster stays under the private work directory as `gap-GAP/decoded-au4-first-two-vcls.i420`.

```sh
python3 probe_au4_restart.py "$AU4_VCL2_ORACLE" "$AU4_VCL1_ORACLE" "$TWO_REFERENCE_WORK" \
  "$FIXTURE" --ffmpeg "$FFMPEG"
python3 test_au4_restart.py "$AU4_VCL2_WORK" "$AU4_VCL2_ORACLE" "$FIXTURE" "$HEADERS" \
  "$AU4_VCL1_WORK" "$AU0_RASTER" "$AU3_RASTER" --verilator "$VERILATOR"
```

Regenerate the extension receipt with the private trace and exact Annex B prefix from `$TWO_REFERENCE_WORK` and a stock FFmpeg executable. This step decodes six pictures with one worker and creates only the JSON receipt. Using another stock FFmpeg binary changes its recorded executable hash.

```sh
python3 audit_au4_extension.py "$TWO_REFERENCE_WORK/private-original-au4-au5-trace.log" \
  "$TWO_REFERENCE_WORK/private-original-au0-through-au5.h264" "$FIXTURE/packet_manifest.json" \
  "$EXTENSION_RECEIPT" --ffmpeg "$FFMPEG"
```

## Packed reference reads through the same restart

The four-credit [packed AU3 predictor](../qpel/README.md#joined-reads-from-the-packed-reference-port) also handles the first two original AU4 slices. The replay uses the live B-picture motion and the pinned AU0 reference. A serializer hands each four-pixel group to the existing scalar residual reconstruction. Both schedules match all 3,041,280 reconstructed I420 bytes, each syntax and arithmetic restart checkpoint, and the full spatial Direct log. VCL 2 positively terminates at MB7919 after 65,572 bits with range 432, offset 433 and 8,197 drained original bytes. [Packed restart receipt](sony-b-au4-packed-reference-rtl.json)

| Schedule | Scalar VCL 2 cycles | Packed VCL 1 cycles | Packed VCL 2 cycles | Joined packed cycles |
| --- | ---: | ---: | ---: | ---: |
| Zero gaps | 60,242,235 | 3,571,818 | 3,761,809 | 7,333,627 |
| Three-cycle gaps | 143,795,768 | 8,195,654 | 8,673,596 | 16,869,250 |

VCL 2 accepts 219,464 aligned 32-byte reference beats in either schedule, for 7,022,848 transferred bytes. The scalar control requests 28,263,616 sample bytes. At a modeled 125 MHz, the unstalled VCL 2 takes 144,441 cycles less than the 3,906,250-cycle budget of one slice lane at 32 pictures/s. The three-cycle schedule gates every scalar output sample and limits the observed memory occupancy to one beat. Measure the four-lane residual handoff and a longer ordered-refill schedule before extrapolating the result to the DDR-backed decoder.

```sh
python3 replay_au4_packed_reference.py "$AU4_VCL2_WORK" "$AU4_VCL2_ORACLE" "$PACKED_PREDICTOR_SNAPSHOT" \
  "$AU0_RASTER" "$AU3_RASTER" "$PACKED_AU4_REPLAY" --verilator "$VERILATOR"
```

The packed predictor snapshot uses the five exact RTL hashes in its four-credit [test receipt](../qpel/qpel-p-reference-credits4-replay.json). The replay checks the complete native vectors, both reference rasters and the original stock strip before running. The split Verilator build uses one compiler worker and took 17.26 seconds with about 253 MiB peak resident memory on this workstation.

### Prediction backpressure and four-pixel reconstruction

With scalar reconstruction, applying three-cycle gaps only at the prediction handoff raises VCL 2 from 3,761,809 to 8,454,623 cycles. That accounts for 95.54% of the increase seen when all three-cycle gates are active. Reference-only gaps take 4,072,618 cycles, and adding the original syntax gaps takes 4,207,800 cycles with the scalar prediction sink ready. The separate ordered-refill driver uses 9–13-cycle memory responses and exercises all four read credits. It takes 4,925,897 cycles with the scalar handoff. [Stall attribution receipt](sony-b-au4-packed-stall-attribution.json)

The already proven AU3 reconstruction worker accepts four prediction pixels together. The joined AU4 replay keeps the original syntax, live B motion, input vectors and two native positive terminations. The wider output matches every stock sample and the same Direct motion log under all four schedules. [Four-pixel reconstruction receipt](sony-b-au4-four-wide-reconstruction.json)

| Schedule | VCL 1 cycles | VCL 2 cycles | Joined cycles | Peak reference credits |
| --- | ---: | ---: | ---: | ---: |
| Zero gaps | 2,805,455 | 2,940,391 | 5,745,846 | 1 |
| Three-cycle gaps | 3,858,694 | 4,065,072 | 7,923,766 | 1 |
| Ordered refills | 4,293,641 | 4,481,486 | 8,775,127 | 4 |
| Ordered refills with syntax stalls | 4,421,742 | 4,613,936 | 9,035,678 | 4 |

A separate directed replay injects a failed luma response while four aligned requests are outstanding on original MB3840. The reader drains all four requests, returns one terminal error, and reproduces all 384 stock prediction bytes on retry and after invalidating the drained cache. It checks that a stalled request preserves its reference handle, plane and coordinates. [Directed fault receipt](sony-b-au4-packed-fault.json)

```sh
python3 replay_au4_packed_schedules.py "$AU4_VCL2_WORK" "$AU4_VCL2_ORACLE" "$PACKED_PREDICTOR_SNAPSHOT" \
  "$AU0_RASTER" "$AU3_RASTER" "$AU4_PACKED_SCHEDULES" --verilator "$VERILATOR"
python3 replay_au4_packed_schedules.py "$AU4_VCL2_WORK" "$AU4_VCL2_ORACLE" "$PACKED_PREDICTOR_SNAPSHOT" \
  "$AU0_RASTER" "$AU3_RASTER" "$AU4_FOUR_WIDE" --packed-reconstruction "$AU3_PACKED_WORKER" --verilator "$VERILATOR"
python3 test_au4_packed_fault.py "$AU4_VCL2_ORACLE" "$PACKED_PREDICTOR_SNAPSHOT" \
  "$AU0_RASTER" "$AU4_PACKED_FAULT" --verilator "$VERILATOR"
```

### Sparse four-pixel reconstruction

The AU3 sparse worker takes the live CABAC coded flag from the AU4 inter decoder. It copies prediction for uncoded luma blocks, skips zero chroma work and limits luma scaling to the last nonzero coefficient. The four AU4 schedules produce the same predictions, reconstructed bytes, motion traces, original terminations and packed read counts as the plain four-pixel replay. [Sparse reconstruction receipt](sony-b-au4-sparse-reconstruction.json)

| Schedule | Sparse VCL 1 cycles | Sparse VCL 2 cycles | Joined sparse cycles | Cycles saved in VCL 1 | Cycles saved in VCL 2 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Zero gaps | 1,100,291 | 1,119,427 | 2,219,718 | 1,705,164 | 1,820,964 |
| Three-cycle gaps | 2,191,394 | 2,285,820 | 4,477,214 | 1,667,300 | 1,779,252 |
| Ordered refills | 2,588,477 | 2,660,522 | 5,248,999 | 1,705,164 | 1,820,964 |
| Ordered refills with syntax stalls | 2,752,686 | 2,832,084 | 5,584,770 | 1,669,056 | 1,781,852 |

Both measured slices fit the 3,906,250-cycle budget of an independent 125 MHz slice lane even with ordered refills and syntax stalls. The two slices ran serially in this replay. Full B-picture service still needs coverage of the remaining original slices, their actual reference lists and the shared memory schedule.

```sh
python3 replay_au4_packed_schedules.py "$AU4_VCL2_WORK" "$AU4_VCL2_ORACLE" "$PACKED_PREDICTOR_SNAPSHOT" \
  "$AU0_RASTER" "$AU3_RASTER" "$AU4_SPARSE_REPLAY" --sparse-reconstruction "$AU3_SPARSE_WORKER" --verilator "$VERILATOR"
```

### Third original AU4 slice

The same sparse four-pixel DUT now accepts three original AU4 VCLs in order. The replay preserves all prior VCL 1 and VCL 2 traces and cycle counts. At MB7920 it restarts with no CABAC context updates or carried bytes, reads the original 9-bit initial offset 475, and starts at range 510. VCL 3 consumes all 11,269 CABAC bytes and positively terminates at MB11999, bit 90,145, range 256 and offset 257. The complete third-slice source trace matches the earlier sealed syntax and reference digest. [Third-VCL source oracle](sony-b-au4-vcl3-source.json)

Both schedules match all 4,608,000 I420 bytes of the independent 3840×800 stock strip. The third slice matches 1,847 raster Direct candidate records, 216,950 aligned 32-byte reference beats, and all 26 residual slots at each of the 11 original coded inter luma 4×4 macroblocks. The ordered-refill schedule reaches four in-flight beats and stalls the third slice's header, coefficient, terminate and reconstruction handshakes. [Three-VCL sparse RTL receipt](sony-b-au4-vcl3-sparse-reconstruction.json)

| Schedule | VCL 1 cycles | VCL 2 cycles | VCL 3 cycles | Three slices serially |
| --- | ---: | ---: | ---: | ---: |
| Zero gaps | 1,100,291 | 1,119,427 | 1,239,887 | 3,459,605 |
| Ordered refills with syntax stalls | 2,752,686 | 2,832,084 | 2,935,232 | 8,520,002 |

Under the tested stalls, VCL 3 leaves 971,018 cycles in the 3,906,250-cycle budget for an independent 125 MHz lane at 32 pictures/s. This receipt covers 12,000 of AU4's 32,400 macroblocks in simulation. The four-slice replay below extends that coverage. Full-picture closure still requires joined VCLs 5–8, including intra 8×8 in VCLs 5 and 7 and live L1 reads in VCL 7. AU5 needs its own original L1 and mixed-list coverage. The full decoder still needs shared DDR arbitration, decoded-picture-buffer and display-order retirement, and closure of the longest AU0 I-picture slice before the FPGA scaler and encoder can be qualified end to end.

Use the retained VCL 2 source probe, original two-reference archive and the sparse two-VCL run from the preceding commands. The stock FFmpeg executable must match the third-VCL oracle's recorded hash. The single-worker Verilator build takes about 17 seconds and 253 MiB peak memory. The private captures and emitted vectors stay in the output folders.

```sh
python3 probe_au4_vcl3.py "$AU4_VCL3_ORACLE" "$AU4_VCL2_ORACLE" "$TWO_REFERENCE_WORK" \
  "$FIXTURE" --ffmpeg "$FFMPEG"
nice -n 15 python3 replay_au4_vcl3_sparse.py "$AU4_VCL2_WORK" "$AU4_VCL2_ORACLE" \
  "$PACKED_PREDICTOR_SNAPSHOT" "$AU0_RASTER" "$AU3_RASTER" "$AU4_VCL3_REPLAY" \
  "$AU4_VCL3_ORACLE" "$FIXTURE" "$HEADERS" "$AU4_SPARSE_REPLAY" "$AU3_SPARSE_WORKER" --verilator "$VERILATOR"
```

### First coded L0 grid in VCL 4

The first native coded B_8×8 grid is MB13806. All four subpartition codes are 1, selecting one whole L0 8×8 partition each from AU0. The packed predictor matched all 384 stock Y, Cb and Cr prediction samples using those four original motion vectors. It took 192 and 296 cycles with immediate and stalled memory, respectively, using the same 60 aligned 32-byte beats. The stalled test reached four credits and also exercised a read fault, exact retry and cache invalidation. This directed test supplies resolved motion and leaves the joined entropy path for VCL 4 open. [Coded-grid prediction receipt](sony-b-au4-vcl4-grid-prediction.json)

The sealed three-VCL entropy source admits grids when `sub_types=0x2222` and `sub_modes=0x492`, which encode four L1 8×8 partitions. MB13806 requires `sub_types=0x1111` and `sub_modes=0x249`. The opt-in VCL4 stage recognizes the L0 shape and carries that selection through MVD neighbor state, the AU0 handle and retained L0 ownership.

```sh
nice -n 15 python3 test_au4_vcl4_grid_prediction.py "$AU4_VCL4_GRID" "$AU4_VCL2_ORACLE" \
  "$TWO_REFERENCE_WORK" "$AU4_VCL2_WORK" "$PACKED_PREDICTOR_SNAPSHOT" "$AU0_RASTER" --verilator "$VERILATOR"
```

### Joined replay through MB13806

The staged decoder accepts the first 1,807 original VCL 4 macroblocks after the three complete slices in one instance. It preserves the earlier syntax and Direct logs and cycle counts. At MB13806 both schedules match all four signed motion vectors, the AU0 reference handle, 12 subtype context updates, 36 MVD context updates and all 26 residual slots. The live decoder reaches MB13807 after bit 42,857 at range 484 and offset 261. The complete macroblock-ordered prefix matches all 5,301,888 independently decoded I420 bytes. [Joined L0 grid receipt](sony-b-au4-vcl4-l0-grid-rtl.json)

| Schedule | Three complete slices | VCL 4 prefix cycles | Joint cycles through MB13806 |
| --- | ---: | ---: | ---: |
| Zero gaps | 3,459,605 | 578,206 | 4,037,811 |
| Ordered refills with syntax stalls | 8,520,002 | 1,312,856 | 9,832,858 |

The fourth slice prefix matches 829 raster Direct candidate records and issues 97,304 aligned 32-byte beats under each schedule. The stalled run reaches four reference credits. The directed admission test accepts the existing L1 metadata and rejects mixed-list, subdivided, weighted, unretired and failed subtype cases. The directed MB13806 predictor also drains four accepted requests on a read fault and reproduces the exact samples after retry and invalidation.

The complete VCL4 replay below extends the same admission path to the other seven original grids and the positive termination at MB16079.

```sh
nice -n 15 python3 replay_au4_vcl4_l0_grid.py "$AU4_VCL2_WORK" "$AU4_VCL2_ORACLE" \
  "$PACKED_PREDICTOR_SNAPSHOT" "$AU0_RASTER" "$AU3_RASTER" "$AU4_VCL4_JOIN" \
  "$TWO_REFERENCE_WORK" "$FIXTURE" "$HEADERS" "$AU4_VCL3_REPLAY" "$AU3_SPARSE_WORKER" \
  --verilator "$VERILATOR" --ffmpeg "$FFMPEG"
"$VERILATOR" --binary --timing -j 1 --Wall --top-module test_au4_l0_grid_admission \
  --Mdir "$AU4_GRID_ADMISSION_OBJ" test_au4_l0_grid_admission.sv avc_cabac_b_single_list_grid_admission.sv
"$AU4_GRID_ADMISSION_OBJ/Vtest_au4_l0_grid_admission"
```

### Complete original VCL 4

The full replay keeps the opt-in L0 admission and every RTL source byte from the joined prefix deck. The watchdog retires all 4,080 original VCL 4 macroblocks, including eight L0 8×8 grids and 212 coded inter luma 4×4 macroblocks. Both schedules match the complete sealed syntax and reference trace, the first three slices and the prior MB13806 prefix. The output matches all 6,174,720 independent stock I420 bytes across 16,080 macroblocks. The capture stores Y, Cb and Cr samples in macroblock order. [Complete VCL4 RTL receipt](sony-b-au4-vcl4-complete-rtl.json)

| Schedule | VCL 4 cycles | Four complete slices serially |
| --- | ---: | ---: |
| Zero gaps | 1,361,972 | 4,821,577 |
| Ordered refills with syntax stalls | 3,017,282 | 11,537,284 |

Both runs match 2,023 spatial Direct candidate checks and issue 221,726 aligned 32-byte reference beats. The stalled run reaches four reference credits. VCL 4 consumes all 12,682 native CABAC payload bytes and positively terminates at MB16079, bit 101,452, range 432 and offset 433. It leaves 888,968 cycles in the independent 125 MHz, 32 pictures/s slice-lane budget under the tested stalls. The measured four-slice total is serial model time.

```sh
nice -n 15 python3 replay_au4_vcl4_complete.py "$AU4_VCL2_WORK" "$AU4_VCL2_ORACLE" \
  "$PACKED_PREDICTOR_SNAPSHOT" "$AU0_RASTER" "$AU3_RASTER" "$AU4_VCL4_COMPLETE" \
  "$TWO_REFERENCE_WORK" "$FIXTURE" "$HEADERS" "$AU4_VCL3_REPLAY" "$AU3_SPARSE_WORKER" \
  "$AU4_VCL4_JOIN" --verilator "$VERILATOR" --ffmpeg "$FFMPEG"
```

VCL 5 starts at MB16080 with initial offset 477. Its first native intra 8×8 macroblock is MB16327 at macroblock coordinates (7, 68), with coded block pattern 31, QP23 and delta +1. The [AU2 live intra handoff and re-entry replay](../b_au2_picture/README.md) supplies checks for current-picture neighbors, including left MB16326 and the above row's MB16086–16088. The original intra CABAC terminate bin is zero at bit 8,053, range 282 and offset 24. The subsequent west-edge and next-row checks are at MB16328 and MB16567. [Original VCL5 source checkpoint](sony-b-au4-au5-extension-source.json)

### Directed original VCL5 intra witness

The separate VCL 5 model starts at MB16080 and runs through MB16328. Its first-row Direct at MB16204 follows the coded L0 grid at MB16203. The source expects the grid's top-right motion vector (-10, 13), so this deck extends the first-row cache's existing right-partition selection to coded 8×8 grids. The earlier VCL 4 decks retain their sealed RTL bytes.

The unchanged embedded intra worker decodes MB16327 with luma modes [2, 0, 2, 5] and chroma mode 3 using the original AU4 scaling lists. Both schedules check 75 causal luma and chroma samples, all 14 coefficient slots and all 384 reconstructed samples. The line store publishes 64 right and bottom samples, and MB16328 consumes 32 exact west-edge samples before retiring its original inter decode. The live arithmetic state after MB16328 is bit 8,125, range 430 and offset 52. The 249-macroblock model takes 96,103 cycles with zero gaps and 194,288 cycles with ordered refills and syntax stalls. [VCL5 intra witness receipt](sony-b-au4-vcl5-first-intra-rtl.json)

The same-instance replay below extends this witness through MB16567 after the four complete original slices.

```sh
nice -n 15 python3 replay_au4_vcl5_first_intra.py "$AU4_VCL2_WORK" "$AU4_VCL2_ORACLE" \
  "$PACKED_PREDICTOR_SNAPSHOT" "$AU0_RASTER" "$AU3_RASTER" "$AU4_VCL5_INTRA" \
  "$TWO_REFERENCE_WORK" "$FIXTURE" "$HEADERS" "$AU3_SPARSE_WORKER" --verilator "$VERILATOR" --ffmpeg "$FFMPEG"
```

### Same-instance VCL5 restart and next-row readback

The opt-in replay carries the four complete original slices into VCL 5 in one decoder instance. The prior four-slice traces, cycles and decoded prefix match their published receipt. At MB16327 the capture writes the live intra samples into the same macroblock-ordered I420 capture as the inter samples. MB16328 consumes the 32-sample west edge, and MB16567 consumes the 32-sample bottom edge from the previous row. The final decode state is MB16568 at bit 14,969, range 494 and offset 93, with terminate bin zero. [VCL5 joined next-row receipt](sony-b-au4-vcl5-next-row-rtl.json)

Both schedules match all 6,362,112 independently decoded I420 bytes across 16,568 macroblocks. The VCL 5 prefix covers 488 original macroblocks, 114 spatial Direct candidate checks and 25,397 aligned 32-byte reference beats. It takes 182,569 cycles with zero gaps and 376,288 with ordered refills and syntax stalls. The serial totals through MB16567 are 5,004,146 and 11,913,572 cycles, respectively. The stalled run reaches four outstanding reads.

The complete VCL5 replay below extends this model from MB16568 to positive termination at MB20159. It uses the first-row grid cache correction from the isolated witness. Earlier replay decks and receipts retain their original hashes.

```sh
nice -n 15 python3 replay_au4_vcl5_through_next_row.py "$AU4_VCL2_WORK" "$AU4_VCL2_ORACLE" \
  "$PACKED_PREDICTOR_SNAPSHOT" "$AU0_RASTER" "$AU3_RASTER" "$AU4_VCL5_NEXT_ROW" \
  "$TWO_REFERENCE_WORK" "$FIXTURE" "$HEADERS" "$AU3_SPARSE_WORKER" "$AU4_VCL4_COMPLETE" \
  --verilator "$VERILATOR" --ffmpeg "$FFMPEG"
```

### Four slice lanes with shared ordered reference service

The Verilator replay clocks four real sparse decoder instances together, one for each original VCL 1–4. The independent controls reproduce the sealed serial results, with one additional reset clock in each fresh lane after the first. The shared schedules grant at most one aligned 32-byte command per clock by round robin and return at most one beat from a common ordered FIFO. The request tag carries the destination lane and its sequence. Each lane can hold four credits. A stalled command must retain its address and a response must match its destination's pending beat. The publication barrier checks that all assigned slices positively terminated and the FIFO drained.

The ready schedule returns each beat one clock after issue. The ordered schedule accepts commands on five of every seven clocks, makes beats eligible for response after 9–13 clocks, and closes the return port every seventeenth clock. The latter also preserves the prior three-cycle CABAC and reconstruction handshake stalls. Per-lane reconstructed I420, Direct candidates, arithmetic checkpoints and accepted reference address order are compared against the independent controls.

| Shared schedule | VCL 1 cycles | VCL 2 cycles | VCL 3 cycles | VCL 4 and barrier cycles | Margin to 3,906,250 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Ready | 1,194,047 | 1,221,304 | 1,325,246 | 1,441,928 | 2,464,322 |
| Ordered refills with syntax stalls | 2,898,678 | 2,989,473 | 3,088,205 | 3,165,527 | 740,723 |

Both schedules return 863,185 aligned reads and match all 6,174,720 original I420 bytes. The stressed FIFO peaks at 10 of 16 entries and averages 3.17 entries per clock. Each lane reaches four credits. The command port accepts a beat on 27.27% of stressed clocks and 59.86% of ready clocks. In the stressed run it closes on 331,883 clocks with eligible offers, and the return port closes on 50,712 clocks with a due response. The measured budget margin applies to these four slices with modeled reference reads. Full-picture service also requires the remaining slices, actual DDR arbitration with writes, and decode-to-output integration. [Four-lane DDR replay receipt](sony-b-au4-vcl1-vcl4-shared-ddr-model.json)

```sh
nice -n 15 python3 replay_au4_shared_ddr.py "$AU4_VCL2_WORK" "$AU4_VCL2_ORACLE" \
  "$PACKED_PREDICTOR_SNAPSHOT" "$AU0_RASTER" "$AU3_RASTER" "$AU4_SHARED_DDR_REPLAY" \
  "$AU3_SPARSE_WORKER" "$AU4_VCL4_COMPLETE" --verilator "$VERILATOR"
```

### Synthesizable four-client reference arbiter

The arbiter registers a two-bit lane tag for every accepted aligned read. Its 16-entry ordered FIFO routes one shared response data bus with one-hot lane valid and error signals. The DDR command retains its round-robin grant under backpressure. A response from the head lane can retire and free a same-cycle credit for another command, including at full occupancy. Each lane has four credits. A downstream error reaches the owning client, and unexpected or errored responses set a sticky fault. The arbiter drains pending commands and registers picture completion after all assigned slices finish and the return FIFO empties.

The directed Verilator scoreboard passes 1,552 addressed commands and responses. It exercises occupancy 16, 821 simultaneous issues and returns, including 393 at full occupancy, pointer wrap, stalled clients, fault, reset and a held publication. [Directed arbiter receipt](sony-packed-reference-arbiter4-test.json)

```sh
"$VERILATOR" --cc --exe --build -j 1 --Wall --top-module avc_uhd_packed_reference_arbiter4 \
  --Mdir "$AU4_ARBITER_OBJ" "$PWD/avc_uhd_packed_reference_arbiter4.sv" "$PWD/test_au4_reference_arbiter4.cpp"
"$AU4_ARBITER_OBJ/Vavc_uhd_packed_reference_arbiter4"
```

The linked RTL replay uses the synthesizable arbiter for lane selection, ordered credits, every 256-bit return beat and picture publication. The external Verilator fixture controls when the modeled memory accepts and returns beats. It matches all 863,185 read addresses in their original per-lane order, all four CABAC terminations and all 6,174,720 stock I420 bytes. [Live RTL arbiter receipt](sony-b-au4-vcl1-vcl4-rtl-reference-arbiter.json)

| RTL arbiter schedule | VCL 1 cycles | VCL 2 cycles | VCL 3 cycles | VCL 4 cycles | Registered publication | Margin to 3,906,250 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Ready | 1,194,047 | 1,221,304 | 1,325,246 | 1,441,928 | 1,441,929 | 2,464,321 |
| Ordered refills with syntax stalls | 2,892,610 | 2,981,181 | 3,082,069 | 3,158,967 | 3,158,968 | 747,282 |

In the stressed test each slice reaches four credits. The global FIFO peaks at 10 entries, averages 3.17 entries and accepts a command on 27.32% of measured clocks. The four-slice model starts with the picture assignment already accepted and includes the registered completion clock. This covers AU4 VCLs 1–4 and their reference reads under the stated service model. An end-to-end frame budget also needs the remaining slices, a joined output writer, real DDR service and the downstream pipeline.

```sh
nice -n 15 python3 replay_au4_shared_ddr_arbiter.py "$AU4_VCL2_WORK" "$AU4_VCL2_ORACLE" \
  "$PACKED_PREDICTOR_SNAPSHOT" "$AU0_RASTER" "$AU3_RASTER" "$AU4_RTL_ARBITER_REPLAY" \
  "$AU3_SPARSE_WORKER" "$AU4_VCL4_COMPLETE" --verilator "$VERILATOR"
```

### Complete original VCL5

The sparse decoder carries the original VCL 5 through all 4,080 macroblocks in the same instance after VCLs 1–4. The prefix through MB16567 matches its earlier trace, cycle counts and reconstructed bytes. The full replay matches all 7,741,440 independent stock I420 bytes across 20,160 macroblocks. VCL 5 checks its one intra and both downstream edge readbacks, all five coded L0 grids, 187 inter luma 4×4 macroblocks, 2,005 Spatial Direct candidate records and 222,734 aligned 32-byte reads. All 12,883 original CABAC bytes drain at MB20159, bit 103,061, range 257 and offset 258 with positive termination. [Complete VCL5 RTL receipt](sony-b-au4-vcl5-complete-rtl.json)

| Schedule | VCL 5 cycles | Five complete slices serially |
| --- | ---: | ---: |
| Zero gaps | 1,381,986 | 6,203,563 |
| Ordered refills with syntax stalls | 3,075,180 | 14,612,464 |

VCL 5 leaves 831,070 cycles in the 125 MHz, 32 pictures/s slice-lane budget under the modeled stalls. The serial replay measures each slice in one decoder, and the shared-memory receipts cover VCLs 1–4 on four separate lanes. VCL 6 is another all-L0 slice, with 45 inter luma 4×4 macroblocks and positive termination at MB24239. VCL 7 adds two intra 8×8 macroblocks and seven actual L1 macroblocks.

```sh
ionice -c3 nice -n 19 python3 replay_au4_vcl5_complete.py "$AU4_VCL2_WORK" "$AU4_VCL2_ORACLE" \
  "$PACKED_PREDICTOR_SNAPSHOT" "$AU0_RASTER" "$AU3_RASTER" "$AU4_VCL5_COMPLETE" \
  "$TWO_REFERENCE_WORK" "$FIXTURE" "$HEADERS" "$AU3_SPARSE_WORKER" \
  "$AU4_VCL4_COMPLETE" "$AU4_VCL5_NEXT_ROW" --verilator "$VERILATOR" --ffmpeg "$FFMPEG"
```

### Complete original VCL6

The same sparse decoder accepts VCL 6 after the first five original slices. Their traces, cycle counts and reconstructed prefix match the earlier receipt. VCL 6 checks all 4,080 original L0 macroblocks, 45 inter luma 4×4 macroblocks, 2,062 raster Direct candidates and 231,975 aligned 32-byte reads. Its positive termination occurs at MB24239, bit 71,290, range 255 and offset 256 after all 8,912 CABAC bytes drain. Both schedules match all 9,308,160 stock I420 bytes across 24,240 macroblocks. [Complete VCL6 RTL receipt](sony-b-au4-vcl6-complete-rtl.json)

| Schedule | VCL 6 cycles | Six complete slices serially |
| --- | ---: | ---: |
| Zero gaps | 1,168,692 | 7,372,255 |
| Ordered refills with syntax stalls | 2,992,794 | 17,605,258 |

VCL 6 leaves 913,456 cycles in the 125 MHz, 32 pictures/s slice-lane budget under the modeled stalls. The next original slice has seven actual L1 macroblocks and two intra 8×8 macroblocks. Its first L1 macroblock is coded 16×16 at MB27572. The first original L1 Spatial Direct macroblock is MB27813. Those modes require both AU0 and AU3 picture references in VCL 7.

```sh
ionice -c3 nice -n 19 python3 replay_au4_vcl6_complete.py "$AU4_VCL2_WORK" "$AU4_VCL2_ORACLE" \
  "$PACKED_PREDICTOR_SNAPSHOT" "$AU0_RASTER" "$AU3_RASTER" "$AU4_VCL6_COMPLETE" \
  "$TWO_REFERENCE_WORK" "$FIXTURE" "$HEADERS" "$AU3_SPARSE_WORKER" "$AU4_VCL5_COMPLETE" \
  --verilator "$VERILATOR" --ffmpeg "$FFMPEG"
```

### First actual L1 read in original VCL7

The standalone VCL 7 model starts on the original MB24240 and runs through MB27572. The first 3,332 macroblocks read AU0 through L0. MB27572 is the first coded L1 macroblock. All three motion-predictor neighbors are on L0, so the original L1 predictor starts at zero and the signed MVD resolves to (16, −1). The archived motion worker selected the AU3 handle but also admitted the L0 neighbor vectors into the L1 predictor. The opt-in derivative filters the candidate vectors and coded MVD magnitudes by the actual selected reference list. [First-L1 source checkpoint](sony-b-au4-au5-extension-source.json)

Both schedules match 1,279,872 independently decoded I420 bytes. The first L1 macroblock issues 39 aligned requests through AU3 handle `0x3124`, checks their prediction against the source trace, and reconstructs the exact luma and chroma planes. After MB27572 the source continues at bit 69,656, range 279 and offset 161. The prefix takes 975,280 cycles with zero gaps and 2,428,431 with ordered refills and syntax stalls. [First-L1 RTL receipt](sony-b-au4-vcl7-first-l1-rtl.json)

The mixed-list replay below extends this witness through the remaining coded L1 macroblocks, the first intra handoff, and live L1 Spatial Direct at MB27813.

```sh
ionice -c3 nice -n 19 python3 replay_au4_vcl7_first_l1.py "$AU4_VCL2_WORK" "$AU4_VCL2_ORACLE" \
  "$PACKED_PREDICTOR_SNAPSHOT" "$AU0_RASTER" "$AU3_RASTER" "$AU4_VCL7_FIRST_L1" \
  "$TWO_REFERENCE_WORK" "$FIXTURE" "$HEADERS" "$AU3_SPARSE_WORKER" \
  --verilator "$VERILATOR" --ffmpeg "$FFMPEG"
```

### Original VCL7 L1 Spatial Direct and first intra

The standalone original slice prefix reaches MB27815 with all seven native L1 macroblocks. The opt-in raster Direct path derives the list from valid A/B/C motion records, retains both actual reference handles and publishes the resolved list and vector. At MB27813 stock uses AU3 candidates (16, 0), (24, 4) and (16, 0). The replay gives the live L1 handle a different test value and verifies that the retained AU3 handle still serves all 48 packed beats. Its exact nonterminal arithmetic state is bit 75,725, range 272 and offset 89. [Source and independent stock oracle](sony-b-au4-vcl7-l1-direct-source.json)

The first intra at MB27575 checks 75 causal samples, 14 coefficient slots, all 384 reconstructed samples and 64 committed edge samples. MB27576 reads back 32 west-edge samples. The L1 16×8 macroblock at MB27815 reads back 32 bottom-edge samples. Both schedules preserve the earlier coded L1 replay and match 1,373,184 stock I420 bytes. The prefix takes 1,055,405 clocks with zero gaps and 2,610,396 with ordered refills and syntax stalls. All seven AU3 macroblocks issue 301 aligned reads in each schedule. [L1 Direct and intra RTL receipt](sony-b-au4-vcl7-l1-direct-rtl.json)

```sh
ionice -c3 nice -n 19 python3 probe_au4_vcl7_l1_direct.py "$AU4_VCL2_ORACLE" "$AU4_VCL7_DIRECT_ORACLE" \
  "$TWO_REFERENCE_WORK" "$FIXTURE" "$HEADERS" --ffmpeg "$FFMPEG"
ionice -c3 nice -n 19 python3 replay_au4_vcl7_l1_direct.py "$AU4_VCL2_WORK" "$AU4_VCL2_ORACLE" \
  "$PACKED_PREDICTOR_SNAPSHOT" "$AU0_RASTER" "$AU3_RASTER" "$AU4_VCL7_DIRECT" \
  "$FIXTURE" "$HEADERS" "$AU3_SPARSE_WORKER" "$AU4_VCL7_DIRECT_ORACLE" "$AU4_VCL7_FIRST_L1" --verilator "$VERILATOR"
```

### Complete original VCL7

The same-instance replay extends VCLs 1–6 through the complete original VCL 7. The earlier six slices preserve their sealed traces, cycle counts and stock-matched pixels. The seventh slice also preserves the standalone prefix through MB27815, including all seven AU3 macroblocks, the first intra and both of its edge readbacks. The second intra is I_8x8 at MB28059 with luma modes [6, 2, 6, 6], chroma mode 0 and luma QP23. Its west and bottom edges are consumed by MB28060 and MB28299. [Complete VCL7 source oracle](sony-b-au4-vcl7-complete-source.json)

Both schedules match all 10,874,880 independent stock I420 bytes across 28,320 macroblocks. VCL 7 checks 1,974 list-specific raster Direct records and 235,033 aligned reference reads. All 11,108 CABAC bytes drain at original MB28319 with positive termination at bit 88,857, range 462 and offset 463. [Complete VCL7 RTL receipt](sony-b-au4-vcl7-complete-rtl.json)

| Schedule | VCL 7 cycles | Seven complete slices serially |
| --- | ---: | ---: |
| Zero gaps | 1,219,242 | 8,591,497 |
| Ordered refills with syntax stalls | 2,985,139 | 20,590,397 |

The original VCL 8 source audit finds 4,080 L0 macroblocks, including 2,338 uniform Spatial Direct grids and two inter luma 4×4 macroblocks. It adds no coded grid or intra requirement. The sealed last CABAC checkpoint is MB32399, bit 69,977, range 314 and offset 315. [Original AU4 source audit](../b_two_reference_source/sony-b-au4-au5-two-reference-source.json)

```sh
ionice -c3 nice -n 19 python3 probe_au4_vcl7_complete.py "$AU4_VCL2_ORACLE" "$AU4_VCL7_ORACLE" \
  "$TWO_REFERENCE_WORK" "$FIXTURE" "$HEADERS" --ffmpeg "$FFMPEG"
ionice -c3 nice -n 19 python3 replay_au4_vcl7_complete.py "$AU4_VCL2_WORK" "$AU4_VCL2_ORACLE" \
  "$PACKED_PREDICTOR_SNAPSHOT" "$AU0_RASTER" "$AU3_RASTER" "$AU4_VCL7_COMPLETE" \
  "$FIXTURE" "$HEADERS" "$AU3_SPARSE_WORKER" "$AU4_VCL7_ORACLE" \
  "$AU4_VCL5_COMPLETE" "$AU4_VCL6_COMPLETE" "$AU4_VCL7_DIRECT" --verilator "$VERILATOR"
```

### Complete original AU4 picture

One sparse decoder instance accepts all eight unchanged AU4 VCLs, using pinned AU0 and AU3 RTL-captured reference surfaces. VCLs 1–7 preserve the prior receipt's traces, cycle counts and output. VCL 8 starts at MB28320 with the original L0 reference and ends at MB32399 with positive CABAC termination at bit 69,977, range 314 and offset 315. The full 8,748-byte VCL payload drains. Every original slice terminates positively, and all 32,400 macroblocks are reconstructed exactly once. [Complete AU4 RTL receipt](sony-b-au4-complete-rtl.json)

Both schedules match all 12,441,600 stock output bytes. The verifier checks macroblock order and independently reassembles standard planar 3840×2160 I420. The standard planar SHA-256 is `a58881fa02ea2613f1aa0db4a497864df3b1aa1a0aeace2d397f3a3ce7b21ff7`. The replay exercises one serial decoder instance and modeled memory service. Continuous Sony clip decode, picture-reference lifecycle on the board, full-picture parallel throughput and FPGA downscale/transcode remain open.

| Schedule | VCL 8 cycles | Complete serial AU4 cycles |
| --- | ---: | ---: |
| Zero gaps | 1,127,417 | 9,718,914 |
| Ordered refills with syntax stalls | 2,854,880 | 23,445,277 |

```sh
ionice -c3 nice -n 19 python3 replay_au4_complete.py "$AU4_VCL2_WORK" "$AU4_VCL2_ORACLE" \
  "$PACKED_PREDICTOR_SNAPSHOT" "$AU0_RASTER" "$AU3_RASTER" "$AU4_COMPLETE" \
  "$TWO_REFERENCE_WORK" "$FIXTURE" "$HEADERS" "$AU3_SPARSE_WORKER" \
  "$AU4_VCL5_COMPLETE" "$AU4_VCL7_ORACLE" "$AU4_VCL7_COMPLETE" \
  --verilator "$VERILATOR" --ffmpeg "$FFMPEG"
```

### Eight original slices sharing a reference port

Eight live copies of the sealed decoder receive one original slice each. The fixture supplies unchanged CABAC bytes, original header fields, quantization weights and co-located motion metadata. The original slices disable deblocking. The fixture keeps the pinned AU0 and AU3 reference surfaces distinct and returns the actual selected 32-byte beat after checking its handle and address. The per-slice oracle checks CABAC, retained list and motion, all three intra blocks and their edge consumers, all eight positive terminations, and complete stock planar I420. [Original source audit](../b_two_reference_source/README.md)

The independent lanes reproduced each prior serial slice duration, allowing one local reset clock on slices 2–8. The slowest was VCL 5 at 3,075,181 clocks with ordered refills and syntax stalls. With one shared read port, the host scheduler provisioned four credits per lane, applied ordered 9–13 clock refill latency, closed the command port for two of every seven clocks and closed the return port for one of every seventeen. The full stressed picture completed in 3,439,533 clocks, leaving 466,717 clocks in the 125 MHz, 32 pictures/s interval. All 1,778,544 read addresses preserve their own lane order, and global occupancy peaks at 10, averaging 6.27 beats. The ready host case completed in 1,888,575 clocks. [Eight-slice host service receipt](sony-b-au4-eight-slice-shared-ddr-model.json)

```sh
ionice -c3 nice -n 19 python3 replay_au4_eight_slice.py "$AU4_VCL2_WORK" "$AU4_VCL2_ORACLE" \
  "$PACKED_PREDICTOR_SNAPSHOT" "$AU0_RASTER" "$AU3_RASTER" "$AU4_EIGHT_HOST" "$AU3_SPARSE_WORKER" "$AU4_COMPLETE" \
  "$AU4_VCL5_COMPLETE/private-intra-16327.txt" "$AU4_VCL7_ORACLE/private-intra-27575.txt" \
  "$AU4_VCL7_ORACLE/private-intra-28059.txt" --verilator "$VERILATOR"
```

The synthesizable eight-client arbiter replaces the host's grant, ordered return tagging and picture publication decisions. With the same ordered refills and syntax stalls, it registers completion at **3,435,346 clocks**, one clock after the last slice finishes and after all shared reference reads return. This leaves **470,904 clocks** in the 32 Hz interval at an assumed 125 MHz. The slowest slice is VCL 5, every lane reaches four credits and the aggregate queue peaks at 10. The ready case completes in **1,899,684 clocks**. Both cases match all per-lane read sequences and the full 12,441,600 stock I420 bytes. [Eight-slice RTL arbiter receipt](sony-b-au4-eight-slice-rtl-reference-arbiter.json) · [Standalone arbiter checks](sony-packed-reference-arbiter8-test.json)

In a second stressed run the model also withdraws read-ready every eighth clock. The resulting **3,569,882-clock** completion leaves **336,368 clocks** in the comparison interval. It matches the same tagged read order and entire stock picture. This estimates the cost of reserving periodic command slots for competing output writes.

The model starts after picture assignment and transfers reference data through one modeled read port. Its cycle budget excludes the on-board writer, native packet and reference lifetime management, physical DDR timing, FPGA timing and area closure, and the downstream scaler and encoder.

```sh
ionice -c3 nice -n 19 python3 replay_au4_eight_slice_arbiter.py "$AU4_VCL2_WORK" "$AU4_VCL2_ORACLE" \
  "$PACKED_PREDICTOR_SNAPSHOT" "$AU0_RASTER" "$AU3_RASTER" "$AU4_EIGHT_RTL" "$AU3_SPARSE_WORKER" "$AU4_COMPLETE" \
  "$AU4_VCL5_COMPLETE/private-intra-16327.txt" "$AU4_VCL7_ORACLE/private-intra-27575.txt" \
  "$AU4_VCL7_ORACLE/private-intra-28059.txt" --verilator "$VERILATOR" \
  --schedules ordered-refills-with-syntax-stalls zero-gaps --write-slot-period 8
```

### Eight-client reference arbiter

The eight-client arbiter uses a local round robin in each four-lane group and alternates priority between eligible groups. Each lane has four credits. The 32-entry FIFO preserves global issue order and routes the next DDR response to the recorded lane. With all eight slices assigned, picture publication waits for all eight done signals, any held command, and the final ordered response.

The isolated RTL scoreboard matched 1,943 commands and responses, including 393 full-FIFO refills that retired a response and accepted a new command on the same edge. It checked balanced and asymmetric group traffic, stalled commands and responses, a backpressured final response, held publication, malformed and stray responses, and reset. Joined eight-slice cadence remains to be measured. [Directed eight-client receipt](sony-packed-reference-arbiter8-test.json)

```sh
python3 stage_au4_reference_arbiter8.py "$AU4_ARB8_RTL/avc_uhd_packed_reference_arbiter8.sv"
python3 test_au4_reference_arbiter8.py "$AU4_ARB8_TEST" --verilator "$VERILATOR"
```
