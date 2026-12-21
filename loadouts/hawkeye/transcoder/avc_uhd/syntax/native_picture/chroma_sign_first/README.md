# Sony chroma SIGN-to-FIRST

The independent original AU0 VCL4 replay matched all 4,080 CABAC boundaries and identified **54,244** within-block coefficient continuations. It found **17,990** DC continuations across 25,938 coefficients in 7,948 coded blocks, and **36,254** AC continuations across 61,597 coefficients in 25,343 coded blocks. The other 33,291 coefficients are the first in their block. The original AC clip stops at 13 populated levels in a block. The directed test also exercises all 15 legal AC positions and all four DC positions. [Independent source census](sony-au0-vcl4-chroma-continuations.json)

The overlay changes only the shared chroma residual worker and reuses the exact I16 chained coefficient engine. The worker preserves the existing DC base 257 and AC base 266 translations, map successors, coded-block flags, and inverse scan. It counts marked coefficients before issuing levels. During the current SIGN the engine prepares two possible next FIRST contexts. A valid SIGN can retire the coefficient and offer the next FIRST on the same clock. If the bridge cannot take it, the engine holds the selected context. The map remains responsible for the first coefficient of a block. The overlay is disjoint from the LUMA8 owner, CBF mirror, and shared scheduler.

The directed comparison matched 24,909 bin commands and 438 blocks across ready and stalled schedules. It covered 1,468 within-block continuations, 53 injected arithmetic errors, and the illegal positive 32,768 coefficient. Ready cycles fell from **31,890 to 27,132**, and stalled cycles from **92,171 to 86,675**. The stalled candidate handled 892 immediate and 576 held replacements. [Directed receipt](sony-au0-chroma-sign-first-directed.json)

```sh
ionice -c3 nice -n 17 python3 -B profile_chroma_continuations.py \
  "$NATIVE_AU0_WORK/private-picture-vectors.txt" "$NATIVE_AU0_ORACLE/src" "$CHROMA_CENSUS"
ionice -c3 nice -n 17 python3 -B test_chroma_sign_first.py \
  "$PINNED_CHROMA_OWNER" "$PINNED_I16_CHAIN" "$PINNED_SERIAL_LEVEL" "$CHROMA_DIRECTED" --verilator "$VERILATOR"
ionice -c3 nice -n 17 python3 -B replay_chroma_sign_first.py \
  "$NATIVE_AU0_ORACLE" "$NATIVE_AU0_WORK" "$CHROMA_NATIVE" --action replay \
  --sources "$NATIVE_CBF_LUMA8_STAGE" "$NATIVE_PAIR_STAGE" "${CHROMA_ELASTIC_SOURCE_ROOTS[@]}" --verilator "$VERILATOR"
```

The native comparison uses the exact combined CBF/LUMA8 deck as its control. It checks the independent trace of all 219,562 chroma context decisions and adaptations, coefficient and chroma retirement counts, all original I420 samples, and positive termination. The CBF mirror counts and full LUMA8 decision trace also have to match. A fresh native output directory keeps the combined control intact. The paired source monitor observed 87,535 clocks at coefficient result and 87,535 at LEVEL_START. At most 87,535 result edges and 54,244 continuation-start edges are available to this cut before changes elsewhere in the cycle partition. [Combined CBF/LUMA8 control](../luma8_sign_first/sony-au0-luma8-sign-first-cbf-vcl4.json)

The joined replay completed in **4,170,041 clocks**, saving **133,744** from the exact CBF/LUMA8 control. Both chroma workers accepted all 54,244 continuations. Of those, 54,236 launched the arithmetic command on the same clock and matched the authoritative context bank. All 219,562 chroma decision records, the 269,904 LUMA8 records, the 88,723 I16 pair retirements, and the CBF mirror observations matched. It retired 40,800 chroma coefficient blocks and matched all 1,566,720 stock I420 bytes and the original positive macroblock termination.

The measured cut eliminated 87,535 coefficient-result clocks, 54,244 LEVEL_START clocks, and 54,244 bridge clocks without a same-edge replacement. Chroma block-output waits grew by 48,683 clocks, while other block-output waits fell by 23. Header waits grew by 13,618 clocks. One additional late response accounted for the rest of the cycle delta. The slice remains **263,791 clocks** above the 32 Hz budget, equivalent to 29.976 slices per second at an assumed 125 MHz. Fitted timing and hardware throughput remain open. [Joined native receipt](sony-au0-chroma-sign-first-vcl4.json)
