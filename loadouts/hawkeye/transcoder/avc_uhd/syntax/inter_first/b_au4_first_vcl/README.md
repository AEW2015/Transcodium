# Native Sony AU4 first VCL

This replay extends the [two-row proof](../b_au4_second_row/README.md) through MB3839, the last macroblock in AU4’s first VCL. It reuses the same compiled decoder RTL and compares the first 480 macroblock transcripts and the first 120 raster Direct candidate records byte for byte against the prior runs. One decoder instance consumes the original 9,034-byte CABAC payload for each stall schedule. The positive terminate bin at MB3839 occurs at bit 72,271, range 398 and offset 399.

The source contains 1,817 coded 16×16, 82 coded 16×8, 103 coded 8×16, 1,271 coded Direct and 567 B-skip macroblocks. The replay checks native MVDs, inferred motion, CABAC checkpoints, coefficients and reconstructed samples. Inter samples come from the pinned AU0 RTL capture. The co-located motion records for spatial Direct come from the instrumented source decode of AU3. The runner writes accepted Y, Cb and Cr output handshakes as a 3840×256 I420 strip and compares all 1,474,560 bytes with an independent stock FFmpeg decode of the original camera stream. [Source oracle](sony-b-au4-vcl1-source.json)

Both schedules matched the entire strip and the same 1,717 RTL spatial Direct candidate records. Six Direct or B-skip blocks used above-left when above-right was unavailable at the picture edge, including MB3839. The three-cycle schedule exercised backpressure on headers, coefficients, terminate events and reconstructed pixels. Both schedules issued 25,305,856 scalar reference sample reads. [RTL replay receipt](sony-b-au4-vcl1-rtl.json)

| Stall schedule | Model cycles | Exact stock I420 bytes |
| --- | ---: | ---: |
| Zero gaps | 54,140,725 | 1,474,560 |
| Three-cycle gaps | 128,894,246 | 1,474,560 |

## Reproduce

Prepare the original fixture, pinned AU0 and AU3 captures, and generated work directories using the [two-row replay instructions](../b_au4_second_row/README.md). Keep the earlier generated RTL work directories beside the two-row work directory. Use fresh work directories for the expanded source oracle and replay. The replay builds with one worker and runs both stall schedules in sequence. Each schedule writes a private `decoded-vcl1.i420` raster under `gap-0` or `gap-3`.

```sh
python3 probe_au4_vcl.py "$AU4_VCL1_ORACLE" "$AU4_ROW2_ORACLE" "$TWO_REFERENCE_WORK" \
  "$FIXTURE" --ffmpeg "$FFMPEG"
python3 test_au4_vcl.py "$AU4_VCL1_WORK" "$AU4_VCL1_ORACLE" "$FIXTURE" "$HEADERS" \
  "$AU4_ROW2_WORK" "$AU0_RASTER" "$AU3_RASTER" --verilator "$VERILATOR"
```
