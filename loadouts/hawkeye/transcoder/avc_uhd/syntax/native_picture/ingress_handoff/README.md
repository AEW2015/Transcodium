# Original Sony AU0 Annex B to native reconstruction

The staged replay joins the existing Annex B framer and header parser to the sealed native AU0 reconstruction worker. It forwards the real prefix and continuation with their original ready/valid signals, header-derived first macroblock and QPY, and continuation error status. It remembers the parsed transform-8×8 enable per original PPS. The fixture supplies the existing pinned quantization matrices and chroma QP offsets.

The positive input contains the original AU0 preamble and the entire first IDR VCL, ending at byte 264,655 immediately before the second VCL start code. The first IDR NAL header is at byte 398 and CABAC starts at Annex B byte **404**, five bytes into its RBSP. The live header selects PPS 3 and QPY 17. CABAC initializes to range 510 and offset 503. MB0 is Intra16 and ends with a zero terminate bin at bit 213, range 318 and offset 264.

Both schedules compare every macroblock's arithmetic state and all **1,474,560** stock planar I420 bytes for the 3840×256 strip. The original positive termination occurs at MB3839, bit 2,114,005, range 254 and offset 255. Removing the PPS NALs rejects the IDR before admission. Ending the payload after 1,024 RBSP bytes yields a failed decoder completion after provisional pixel blocks and publishes no strip. [Live ingress receipt](sony-au0-first-vcl-live-ingress.json)

| Schedule | Header accepted cycle | Last pixel cycle | Added cycles over the sealed RBSP input |
| --- | ---: | ---: | ---: |
| Zero gaps | 579 | 11,456,390 | 580 |
| Three-cycle gaps | 1,798 | 11,645,905 | 1,800 |

The live PPS successor supplies the scaling matrices and both chroma QP offsets to reconstruction from the original parameter-set bytes. The live VCL1 writer replay groups Intra16 blocks into the writer's 8×8 chunks and publishes the slice after real decoder completion and the DDR fence. Full AU0 reference publication, subsequent access units and physical decode remain open. [Live PPS successor](../live_pps/README.md) · [Live VCL1 writer replay](../../../surface/au0_live_publication/README.md)

The strongest full-picture AU0 replay already covers all original Intra16 and Intra8 macroblocks. Its slowest slice is VCL 4, MB12000–16079, at **12,418,765** stalled clocks. Residual handling occupies **11,982,536** clocks in that slice. It issues 2,455,165 CABAC decisions, 546,583 bypass commands and 7,263 terminate commands. The measured slice takes 3.18 times the 3,906,250-cycle allowance at 125 MHz and 32 Hz, even with independent slice lanes. [AU0 context handoff profile](../context_handoff/sony-au0-context-handoff.json)

```sh
ionice -c3 nice -n 19 python3 replay_au0_ingress.py "$PRIVATE_FFMPEG_REFERENCE" \
  "$NATIVE_AU0_WORK" "$CONTEXT_WORK" "$BYPASS_WORK" "$AU0_FIRST_VCL_LIVE_INGRESS" \
  --verilator "$VERILATOR"
```

Use the private outputs of the [native AU0 reproduction](../README.md#reproduce) and [context handoff reproduction](../context_handoff/README.md#reproduce). The output directory must be fresh. The runner verifies the source and candidate receipts before accepting any complete capture.
