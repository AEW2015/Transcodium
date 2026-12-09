# Local Sony coded-block contexts

The sealed paired Sony AU0 VCL4 replay spends 54,026 registered reads on I16 luma coded-block flags and 38,656 on chroma coded-block flags. The opt-in overlay mirrors contexts 85–92 and 97–104 in two 8-entry banks. Each entry holds seven context bits and one valid bit. Retired regular bins still update the original context bank, so generic reads retain the same data and sequence. A cold mirror miss still uses the original ROM path. The existing bridge's retiring same-index update takes priority over either the warm mirror or a recent value. The I16 SIG/LAST pair's independent LAST write remains outside these ranges.

The native monitor checks the mirror against the original bank, the command against the newest retiring context, and cold-path coverage per family. The original stalled replay compares all reconstructed samples and CABAC checkpoints, including the positive final bin, and requires the same number of qualified pairs and chroma retirements. Fitted area and timing are open. [Paired native control](../header_lookahead/sony-au0-header-lookahead-i16-pair-vcl4.json)

```sh
ionice -c3 nice -n 17 python3 -B replay_cbf_hot.py \
  "$NATIVE_AU0_ORACLE" "$NATIVE_AU0_WORK" "$CBF_PROOF" \
  --sources "$NATIVE_PAIR_STAGE" "${CHROMA_ELASTIC_SOURCE_ROOTS[@]}" \
  --verilator "$VERILATOR" --action replay
```

Use a fresh output directory. The default `--action stage` checks the original vectors, oracle and source hashes and emits a manifest without compiling. `--action lint` runs Verilator elaboration. `--action replay` runs one build worker and the original stalled source schedule.

The joined replay completed in **4,573,481 clocks**, saving **59,488** from the paired control and remaining **667,231** above the 32 Hz slot at an assumed 125 MHz. The two mirrors removed **54,018 I16** and **38,648 chroma** registered lookup clocks. All 16 addresses retained one cold lookup each, and the remaining context classes retained their original lookup counts. The source did not exercise a same-edge CBF retirement and replacement at the same address.

Of the 92,666 eliminated read clocks, **29,058** returned as residual worker-no-offer clocks and **4,120** as outside-residual clocks. The worker increase came entirely from coefficient outputs waiting on reconstruction or the replay's input schedule. Its internal state-no-offer counts stayed exact. Outside residual, the header state added 4,116 waiting clocks and final DONE added four. The scoreboard matched 4,080 macroblocks, all 1,566,720 stock I420 bytes, all original logical CABAC commands, 88,723 pair retirements and 40,800 chroma block retirements. The positive macroblock 16,079 checkpoint retained 2,252,133 bits, range 262 and offset 263. [Native CBF replay receipt](sony-au0-cbf-hot-vcl4.json)

## Composition with LUMA8 turnover

Both stagers take the sealed paired VCL4 source as their control. Call `stage_cbf_hot.compose_disjoint(sealed_entropy_bytes, stage_luma8_sign_first.sources())` from the new deck generator. The function checks the sealed entropy hash, rejects overlapping filenames, and returns a fresh overlay map. CBF changes the scheduler and adds its bank and monitor. LUMA8 changes the residual worker and adds an independent coefficient chain. Preserve both monitors and every other paired-deck source when materializing the returned map.

Use a fresh manifest and a joined stalled replay to measure the result against the sealed paired and individual receipts. Check both operation classes, all original CABAC checkpoints and stock samples, the pair and chroma retirements, and header/worker wait counters. The measured CBF shift into downstream waits means isolated cycle savings cannot predict the combined slice duration.
