# Same-slice previous-row macroblock store

`avc_i_row_neighbors.sv` reads the top and top-right macroblocks from separate even and odd column RAMs. A response carries both entries and the three top-left corner samples retained from the preceding top lookup. Codes and samples can be supplied using a single request and output handshake per raster column. A subsequent retirement overwrites the current column, after which its previous contents are no longer needed in that row. The RAMs use synchronous reads and require no array reset.

Start each row-aligned slice with `slice_start_valid` while `slice_start_ready` is high. The first row has no top neighbors. The last column suppresses top-right, and column zero suppresses top-left. Accept the response before retiring the current column. Retirement of the last column makes the row available for the next set of queries. Starting a slice discards prior neighbor availability through the control state.

Each pixel field packs 16 Y samples in bits 0–127, eight Cb samples in bits 128–191, and eight Cr samples in bits 192–255, in increasing horizontal sample order from the least-significant byte of each plane. The three-byte corner output orders Y, Cb, and Cr from least-significant byte to most-significant byte.

The test packs the 35-bit metadata field as follows.

| Bits | Original macroblock's bottom-edge state |
| --- | --- |
| 0–15 | Four 4×4 luma prediction modes left to right, four bits per mode |
| 16 | Intra16 class |
| 17 | Intra8 transform flag |
| 18 | PCM class |
| 19 | Nonzero chroma prediction mode |
| 20–21 | Bottom-left and bottom-right luma coded pattern bits |
| 22–23 | Chroma coded pattern |
| 24 | Intra16 luma DC coded flag |
| 25–28 | Four luma residual coded flags, duplicating the containing I8 coded flag where applicable |
| 29–30 | Cb and Cr DC coded flags |
| 31–34 | Bottom-left and bottom-right chroma residual coded flags, Cb then Cr |

Both stall tests read the exact original Sony bottom samples across the first three previous rows, plus authentic entropy metadata from the first row. The later metadata fields use deterministic patterns to check bank overwrite and restart behavior. A second-row query for column zero receives the original first MB top edge and the next original MB's top-right edge. This test inserts the independent stock evidence directly into the store. [Previous-row receipt](sony-row-neighbors.json) · [Native first-row receipt](../native_row/sony-native-first-row.json)

## Reproduce

Run the native first-row comparison first. Then use its private scratch output containing the pinned FFmpeg UHD I420 frame and normalized source entropy trace.

```sh
python3 loadouts/hawkeye/transcoder/avc_uhd/syntax/row_neighbors/test_sony_row_neighbors.py \
  "$PRIVATE_NEIGHBORS" "$PRIVATE_ROW" --verilator "$VERILATOR"
```

The cross-row join will query this state before macroblock type, inject the top coded flags and prediction modes into the existing syntax and residual workers, and retire the reconstructed bottom edge after pixel acceptance. At column zero, previous QP and QP delta still come from the preceding coded macroblock while the left pixel and syntax neighbors are unavailable. The first second-row macroblock of the chosen Sony slice is Intra16. Verify its native entropy and full pixels before extending across the rest of the picture. [First I-picture software reference](../../reference/README.md)

## Arria 10 memory inference

Quartus Prime Pro 26.3 Build 114 inferred two 120×291 simple dual-port block memories with 69,840 total memory bits on the 10AX048E4F29E3SG. It estimates 329 ALMs for the standalone logic. This synthesis uses the default 240-column, 35-bit metadata configuration. Dedicated block count and timing require the integrated fit. [Synthesis receipt](sony-row-neighbors-arria10-synthesis.json)

To reproduce, make a new Quartus project with revision and top-level entity `avc_i_row_neighbors`, set device `10AX048E4F29E3SG`, add `avc_i_row_neighbors.sv`, and set `NUM_PARALLEL_PROCESSORS` to 2. Add a single clock constraint, `create_clock -name avc_clk -period 8.000 [get_ports clk]`. Run `quartus_syn avc_i_row_neighbors -c avc_i_row_neighbors` and check the Inferred RAMs table for both banks.
