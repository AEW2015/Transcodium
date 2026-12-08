# Native Sony AU4 restart between its first two VCLs

One decoder instance accepts the two original slices in order. The replay compares the full first-slice macroblock and CABAC trace to the [sealed first-VCL replay](../b_au4_first_vcl/README.md), including its positive termination at MB3839. The same instance accepts the second slice at picture address MB3840 with zero CABAC context updates, 9 bits read, range 510 and offset 476. The top neighbor stays unavailable for the first row of the new slice. MB3840 decodes a coded L0 16×16 partition with motion (-6, 25) in quarter-pel units, coded block pattern 13, an 8×8 transform, and luma QP26 after the slice starts at QP25. MB3841 uses left-only spatial Direct. MB4080 starts the second row and uses the retained above and above-right vectors from the new slice.

The second VCL uses 8,197 original CABAC bytes. Its positive terminate at MB7919 occurs at bit 65,572, range 432 and offset 433. The stock source contains 1,755 coded 16×16, 94 coded 16×8, 67 coded 8×16, 1,264 coded Direct and 900 B-skip macroblocks in this slice. [Stock second-VCL source oracle](sony-b-au4-vcl2-source.json)

The replay writes accepted Y, Cb and Cr samples for both slices as a 3840×528 I420 strip. It compares the entire strip to the stock-matched first slice and an independent stock FFmpeg decode of the second. Inter reference pixels come from the pinned AU0 RTL capture. Co-located AU3 motion comes from the instrumented source decode.

Both schedules matched all 3,041,280 I420 bytes across 7,920 macroblocks. The second slice provided 2,042 matching raster Direct candidate records, including eight above-left fallbacks, and issued 28,263,616 scalar reference sample reads in each schedule. The three-cycle schedule stalled headers, coefficients, terminate events and reconstructed pixels. [RTL replay receipt](sony-b-au4-vcl-restart-rtl.json)

| Stall schedule | Joined model cycles | Model cycles after the first VCL |
| --- | ---: | ---: |
| Zero gaps | 114,382,960 | 60,242,235 |
| Three-cycle gaps | 272,690,014 | 143,795,768 |

## Reproduce

Prepare private input fixtures and the generated work directories using the [first-VCL instructions](../b_au4_first_vcl/README.md). Keep the earlier generated RTL work directories beside the first-VCL work directory. Use fresh directories for this source oracle and replay. Compilation uses one worker and starts with at least 18 GiB of available memory. The default runs both schedules in sequence. Use `--gaps 0` or `--gaps 3` for one schedule. The accepted raster stays under the private work directory as `gap-GAP/decoded-au4-first-two-vcls.i420`.

```sh
python3 probe_au4_restart.py "$AU4_VCL2_ORACLE" "$AU4_VCL1_ORACLE" "$TWO_REFERENCE_WORK" \
  "$FIXTURE" --ffmpeg "$FFMPEG"
python3 test_au4_restart.py "$AU4_VCL2_WORK" "$AU4_VCL2_ORACLE" "$FIXTURE" "$HEADERS" \
  "$AU4_VCL1_WORK" "$AU0_RASTER" "$AU3_RASTER" --verilator "$VERILATOR"
```
