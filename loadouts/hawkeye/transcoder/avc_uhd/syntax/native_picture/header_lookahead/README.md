# Native Sony next-header lookahead

The two-entry chroma queue reduced native VCL4 from 4,961,613 to **4,914,629** clocks. Worker no-offer decreased by 211,540 clocks, while time outside residual processing increased by 164,556. The existing combined row buffer creates a real dependency: entropy enters `NEXT_TYPE` after the prior macroblock's CABAC terminal response, but its neighbor response remains behind the prior reconstruction's accepted final sample. The exact replay did not timestamp the separate outside-residual phases, so the 164,556-clock increase cannot all be attributed to that wait. [Measured queue control](../chroma_elastic/sony-au0-chroma-elastic-vcl4.json) · [Combined neighbor retirement](../../row_neighbors/avc_i_row_neighbors.sv)

| Native state | Authoritative update | Consumer |
| --- | --- | --- |
| Bottom prediction modes `metadata[15:0]`, I16 indicator `[16]`, transform flag `[17]`, PCM bit `[18]` | Accepted entropy header. PCM is zero in the supported Sony path. | Next-row TYPE and PRED contexts |
| Chroma-mode nonzero `[19]`, bottom luma CBP `[21:20]`, chroma CBP `[23:22]` | Accepted entropy header | Next-row PRED and QP contexts |
| Luma DC `[24]`, four bottom luma CBFs `[28:25]`, chroma DC `[30:29]`, bottom Cb and Cr AC CBFs `[34:31]` | Accepted coded-block results, including zero-coded blocks. Complete when the final coefficient block has been accepted, even when the chroma FIFO still owns it. | Next-row residual contexts |
| Left I16/transform, right prediction modes, chroma-mode flag, current QP and delta, and left luma/chroma CBFs | CABAC already commits these locally from the syntax and coefficient handshakes. Clear left availability at a row boundary. | Next macroblock in the same row |
| Bottom Y, Cb and Cr samples, prior-row top/right/left samples, and the reconstruction left-pixel edge | Reconstruction collects sample data on accepted pixels. The row retirement publishes the complete bottom edge after the accepted final pixel. | Prediction and reconstructed output |

## One pending syntax header

1. Give the syntax and pixel state independent row-ledger cursors. Write the complete 35-bit syntax entry at the successful CABAC macroblock TERMINATE handshake. The ingress side has already accepted the last block and recorded its coded flag by then. A zero terminal bin permits the next syntax address. A positive terminal bin commits the final metadata and prohibits another header. Keep the existing local left-context updates. The syntax ledger needs the same-slice top column only. For the initial row-aligned Sony slice, the existing raster geometry rejects top metadata on its first row.
2. Preserve the existing pixel ledger's left/bottom sample updates, top/right bank reads and rolling prior-column corner. It advances only when the accepted final pixel makes the prior bottom edge complete. Give its lookup the same tagged address as the pending header. A row wrap and the last column retain the original top-right and corner validity rules. Syntax reads or writes must never advance the pixel cursor or alter the saved corner state.
3. Allow a single pending header to be prepared from successful predecessor termination and the matching syntax ledger entry. One retained header needs about 102 bits for the existing address, transform, prediction, QP and metadata fields before valid and epoch. Hold it until the matching pixel edge is available, the reconstruction owner is free and the old chroma queue is empty. In the smallest prototype, the existing CABAC `HEADER` hold can serve as that slot. Keep residual start tied to actual reconstruction admission, so one pending header cannot create two live residual owners.
4. Key the syntax row, pixel row, header and any queued blocks by slice epoch and absolute macroblock address, or equivalent row/column state proven to be in lockstep. Compare slice epoch and row generation on reads before asserting availability. At commit, record the metadata before the predictor workers read it. On a decode or reconstruction fault, cancel the slice epoch and pending header, flush outstanding coefficients and suppress successful publication. An early parser may already have adapted contexts. The existing error path reinitializes them for a new slice, so this prototype can discard the failed epoch rather than roll back CABAC state. Preserve the pixel and writer retirement barriers on the successful path.

```mermaid
flowchart LR
    C[Successful CABAC macroblock termination] --> S[Syntax row commit]
    S --> H[Prepare one tagged next header]
    P[Accepted final reconstructed pixel] --> R[Pixel row commit and edge lookup]
    H --> J[Matching header and pixel-edge admission]
    R --> J
    Q[Prior chroma queue empty] --> J
    J --> X[Begin next reconstruction and residual]
```

Splitting the current row storage uses a 240 × 35-bit syntax field array and retains the existing 240 × 256-bit pixel data width, before validity or tags. Keep read-before-overwrite behavior at each column when the next row starts. The existing dual pixel-bank layout still supplies adjacent-column top and top-right data. A prototype may retain an extra syntax mirror for a smaller functional change, then use the split layout only after exact source coverage and a fitted result.

## Directed original-source ledger

The standalone RTL separates the 35-bit syntax-row storage from all pixel retirement signals. A synchronous read owns one epoch and absolute macroblock address. Its response holds until accepted, after which the matching CABAC completion may update that column. The first row never reads retained data. A new slice cannot assert top availability until it has fully written its first row. Reset and abort suppress a held response. A wrong address or stale query or commit epoch faults the ledger and closes it until recovery. Positive termination closes the final ownership claim.

The existing source arithmetic oracle regenerated every syntax word from original Sony AU0 VCL4. It compared all **4,080** macroblock boundaries with the sealed bit position, arithmetic range, offset and transform class before committing the original terminal bin. The standalone RTL test matched **3,840** exact previous-row words, the 240 first-row unavailable entries, **16** row wraps and **8,048** held response cycles. It also checked a live-response abort, two stale epoch faults, a wrong macroblock address and closure after positive termination. One Verilator worker used **237,432 KiB** and **2.46 seconds** to build the isolated ledger. The proof covers one row-aligned original I-slice with I16 and I8 transform modes. [Original source and RTL ledger receipt](sony-au0-vcl4-syntax-row-ledger.json)

The 4,079 successor headers require **56,367** arithmetic commands in total, with 8–42 per header. At one arithmetic edge per command, the exact command distribution gives **32,632**, **48,144**, or **56,198** useful bin edges inside uniform hypothetical pixel-credit windows of 8, 16, or 32 clocks, respectively. These windows describe the sensitivity of the existing source workload. The conditional counts do not include lookup stalls or represent observed credit windows.

## Measure before fitting

Instrument the current native model on each inter-macroblock transition. Record successful predecessor TERMINATE commit, matching syntax row availability, pixel row retirement and candidate reconstruction credit, actual TYPE start, completed QP/header, and accepted reconstruction header. To characterize physical resource dependencies, record both luma-mode ready bits and the address/epoch of each row response, plus the FIFO empty edge and downstream waiting reason. A future replay must match every address, CABAC checkpoint, coded-block status, prediction sample, and pixel. Useful forced apertures include row wrap, last-column top-right unavailability, stale epoch on reset, and reconstruction failure with a pending header.

With recorded service latencies held fixed, the local header opportunity is bounded by the smaller of the actual TYPE-through-QP duration and the interval from legal early entropy start to pixel admission credit. `measure_overlap.py --handoffs` computes those local intervals from a CSV with `next_mb`, `prior_terminate_commit`, `syntax_available`, `pixel_credit`, `old_parse_begin`, `old_header_formed`, and `old_header_take`. Its sum is a per-transition opportunity count. A new integrated schedule can change the service trace and actual global savings and must take all 4,079 transitions in the original slice through the exact replay.

The sealed queue run contains **567,593** cycles outside residual work. Removing every one of those clocks with all other work fixed would still leave **4,347,036** clocks, **440,786** over the 32 Hz slot at 125 MHz. A less permissive bound retains **60,483** single-bin acceptances outside residual processing and **4,080** distinct header acceptances. With unchanged residual work, that gives **4,411,599 clocks**, still **505,349** over the slot. Even adding one net saved edge for every one of the **112,581** warm I16 SIG-to-LAST pairs to that idealized bound leaves **4,299,018 clocks**, **392,768** over the slot. The pair savings and header overlap affect different measured phases. Explore both before choosing a native integration to fit. [I16 pair credit trace](../issue_schedule/mps_pair/sony-au0-vcl4-i16-pair-credits.json)

The earlier instrumented control counted 317,899 clocks for TYPE, PRED, and QP together. That historical total does not establish the current overlap opportunity. [Earlier source commands and phase counters](../context_handoff/sony-au0-context-handoff.json)

Run `python3 measure_overlap.py` to reproduce the measured-cycle bounds from the pinned receipts. Give the leaf test a fresh output directory. A joined native test still needs to record stage overlap, exact reconstructed samples and a fitted clock.

```sh
PYTHONDONTWRITEBYTECODE=1 ionice -c3 nice -n 17 python3 test_sony_syntax_row_ledger.py \
  "$NATIVE_AU0_WORK/private-picture-vectors.txt" "$PRIVATE_FFMPEG_REFERENCE/src" \
  "$SYNTAX_ROW_LEDGER_PROOF" --verilator "$VERILATOR"
```

## Opt-in native replay

`stage_header_lookahead.py` overlays the sealed chroma-elastic row top and CABAC scheduler in a fresh deck. The original positive CABAC completion commits the metadata of the just-terminated macroblock. A separate registered grant tags the next header with its slice epoch and absolute macroblock address. The next TYPE, prediction and QP workers can run against that syntax ledger while the previous pixel row lacks retirement credit. The join waits for the pixel-row response of the same macroblock and the prior chroma queue to empty before reconstruction accepts the header. Reset and faults mask old offers and abort the epoch. This pair keeps the copied pixel-row storage and existing residual data path as controls.

`replay_header_lookahead.py` checks every source hash against the [native chroma-elastic receipt](../chroma_elastic/sony-au0-chroma-elastic-vcl4.json), checks the original vectors and independent full stock oracle, and writes a full source manifest. The replay requires original per-macroblock arithmetic boundaries, exact stock I420 samples, positive termination and the original chroma retirements. It counts syntax work before the previous row retires and reports the wider window through the pixel-response grant separately. The executable schedule model checks row-wrap ownership, independent pixel and consumer stalls, duplicate or wrong macroblock rejection and concurrent response cancellation. It is a control model. The synthesizable row-ledger results appear above.

```sh
python3 -B test_header_lookahead_schedule.py
ionice -c3 nice -n 17 python3 -B replay_header_lookahead.py \
  "$NATIVE_AU0_ORACLE" "$NATIVE_AU0_WORK" "$NATIVE_LOOKAHEAD_PROOF" \
  --sources "${CHROMA_ELASTIC_SOURCE_ROOTS[@]}" --verilator "$VERILATOR" --action lint
```

Supply a fresh output directory for each run. `CHROMA_ELASTIC_SOURCE_ROOTS` contains the prior staging directories used to build the sealed chroma-elastic model. The default action stages only. `--action replay` compiles one worker and runs the original stalled VCL4. `--disabled` selects the legacy ownership path and checks exact sealed baseline cycles if used with `--action replay`.

The enabled stalled replay completed in **4,713,737 clocks**, saving **200,892** from the 4,914,629-clock chroma-elastic control. It issued **39,546** syntax commands over **197,518** TYPE, prediction and QP clocks before the previous macroblock's pixel-row retirement. Through the wider pixel-grant window it issued 40,385 commands over 200,851 syntax clocks. All 4,080 syntax claims, pixel requests, pixel responses, reconstruction headers and successful CABAC commits matched. The replay retired all 40,800 chroma blocks and matched 1,566,720 stock I420 bytes. The positive final bin at macroblock 16,079 retained 2,252,133 consumed bits, range 262 and offset 263. At an assumed 125 MHz this slice needs 807,487 fewer clocks for the 32 Hz target. This is a single original slice model with no fitted timing. [Enabled native replay receipt](sony-au0-header-lookahead-vcl4.json)

The measured outside-residual partition accounts for 200,851 of the saved clocks. Only 41 clocks changed in the residual worker's no-offer bucket. The remaining residual work includes 2,948,528 retirements, 972,849 worker no-offer clocks, 332,555 without a same-edge replacement, and 92,847 registered context lookups. The 112,581 warm I16 SIG-to-LAST candidates occur inside the residual partition. One net clock per warm pair would give an optimistic **4,601,156 clocks**, 694,906 above the target. Restricting the first integration to the 88,723 warm pairs whose second bin also needs no renormalization raises that optimistic result to **4,625,014 clocks**, 718,764 above the target. Measure the actual savings with the same compressed stream and ownership checkpoints. [I16 pair opportunities](../issue_schedule/mps_pair/sony-au0-vcl4-i16-pair-credits.json)

`--guard-late-fault` independently stages a sticky result guard after the measured lookahead proof. It retains errors discovered during reconstruction after CABAC enters DRAIN or DONE. The guard reports the error immediately and uses the sticky form to reset pixel and reconstruction ownership when entropy finishes. Both enabled and disabled decks pass Verilator lint and the transaction model covers a late fault through a stalled final result. Use `--guard-late-fault --i16-pair` for the forward candidate that joins the normalized I16 pair leaf with this guard. [I16 staged implementation](../issue_schedule/mps_pair/i16-sig-last-integration.md)

The paired derivative completed VCL4 in **4,632,969 clocks**. It issued and retired all **88,723** eligible pairs where both decisions are normalized, saving **80,768** clocks from the measured header-lookahead control. The **88,723** fewer residual retirement cycles were offset by 7,949 more worker no-offer clocks and six more late-response clocks. Outside-residual and header-overlap counters stayed exact. The paired run again matched all 4,080 macroblocks, the stock I420 strip, the logical CABAC counts and the positive final termination. At an assumed 125 MHz, the slice model remains **726,719 clocks** above the 32 Hz slot. [Paired native replay receipt](sony-au0-header-lookahead-i16-pair-vcl4.json)

### Late reconstruction fault

The directed test runs the completion, flush, reset and sticky pixel-owner logic extracted from the exact paired row top. It injects a reconstruction error after positive CABAC termination during DRAIN, removes that input before DONE, delays chroma clearance, and checks that the stalled result remains an error. It also checks clean recovery in the next epoch and that a fault in the same cycle as an otherwise admissible clean DONE suppresses success immediately. The test drives reconstruction-idle and chroma-empty inputs and checks the result ownership boundary. [Source-bound directed RTL receipt](sony-au0-header-late-fault-seam.json)

```sh
python3 -B stage_fault_seam.py "$NATIVE_PAIR_STAGE/sony_native_row_pixels_tb.sv" \
  "$FAULT_SEAM_STAGE/header_lookahead_fault_seam.sv"
ionice -c3 nice -n 17 "$VERILATOR" --binary --timing -O0 --Wall -j 1 \
  --top-module header_lookahead_fault_tb --Mdir "$FAULT_SEAM_STAGE/obj" \
  "$FAULT_SEAM_STAGE/header_lookahead_fault_seam.sv" header_lookahead_fault_tb.sv
"$FAULT_SEAM_STAGE/obj/Vheader_lookahead_fault_tb"
```

### Next residual cuts

The paired receipt records **92,867** LUMA8 worker-no-offer clocks in LEVEL_START and **92,867** separate clocks at the preceding coefficient result. A temporal cut can offer each subsequent FIRST command as the current SIGN retires, with two precomputed next-context candidates and a held coefficient result. First coefficients in a block need a map-completion admission, so score the continuation cut before counting savings at block start. Treat 92,867 as an upper bound for one removed state edge per level. Eliminating both measured state edges would have a ceiling of **185,734** clocks and requires enough reconstruction and arithmetic credit on both boundaries.

The same run records **54,026** I16 CBF and **38,656** chroma CBF registered reads. A small spatial mirror with eight luma addresses 85–92 and eight chroma addresses 97–104 can offer warm commands directly, while retaining cold ROM initialization and same-index retirement forwarding. Its upper bound is **92,682** clocks before cold misses and command stalls. These registered-read clocks and the LUMA8 no-offer clocks are mutually exclusive in the measured partition. One LUMA8 state edge plus every CBF lookup would still leave **541,170** clocks above the slot. Even the two-state LUMA8 ceiling plus all CBF reads leaves **448,303** clocks above it. [Post-pair counters](sony-au0-header-lookahead-i16-pair-vcl4.json)
