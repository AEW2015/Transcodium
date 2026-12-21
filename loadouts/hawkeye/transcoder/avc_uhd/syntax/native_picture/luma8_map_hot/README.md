# Local LUMA8 map context mirror

The opt-in overlay adds a 15-entry significant-coefficient bank for contexts 402–416 and a nine-entry last-coefficient bank for contexts 417–425. It reuses the proven I16 SIG/LAST mirror and adds **192 logical bits** of context data and validity. The new ranges are disjoint from the I16 banks. All three mirrors use the authoritative CABAC writeback and slice reset. The bridge's priority for a retiring same-index update and its holding registers for an accepted stalled command are unchanged. [I16 map bridge and directed checks](../map_hot_context/README.md) · [I16 level mirror control](../level_hot/README.md)

The LUMA8 map worker already registers its two legal successor addresses. The new mirror supplies the selected address's context data without revisiting the synchronous context bank. The shorter cycle count adds an address decode, bank selection and another input to shared context selection. It still places those operations between a retiring response and the next arithmetic command. Any fitted path pressure there can be addressed by registering both candidate context values before selecting the successor, with retiring-writeback priority preserved. [Exact LUMA8 successor stage](../luma8_map_turnover/README.md)

VCL4 took **5,453,441 cycles**, down **166,028** from the I16 level mirror control. Its 4,080 macroblocks, 1,566,720 stock I420 bytes, and 2,252,133 CABAC bits matched through the positive termination at MB16079. The native monitor checked **265,792** accepted map reads against the authoritative bank and exercised all 24 context indices. Of 166,109 former registered reads, 24 remain as cold first uses. The mirror forwarded 166,085 commands, including **162,498** launched into CABAC on the retiring response edge. [Exact VCL4 replay and source hashes](sony-au0-luma8-map-hot-vcl4.json)

| Measured bridge edge | I16 level mirror control | LUMA8 map mirror | Saved |
| --- | ---: | ---: | ---: |
| Synchronous LUMA8 map reads | 166,109 | 24 | 166,085 |
| Bridge idle with no worker offer | 1,076,582 | 1,076,610 | −28 |
| Bridge waiting for a response | 6 | 35 | −29 |

The slice is still **1,547,191 cycles** over the 32 Hz budget at 125 MHz. A fitted clock reduction of about 3% relative to the control would offset this cut's modeled throughput gain. Fitted timing and physical performance remain unmeasured.

## Reproduction

Give the runner the private native Sony vectors, independent stock raster, and the exact source directories from the local I16 mirrors. It checks source hashes before compiling, runs with the same three-cycle input and syntax gaps, and validates the original full slice against stock pixels and per-macroblock arithmetic state. The new monitor compares the mirror with authoritative context validity and state on every accepted LUMA8 map read.

```sh
PYTHONDONTWRITEBYTECODE=1 ionice -c3 nice -n 17 python3 replay_luma8_map_hot.py \
  "$PRIVATE_FFMPEG_REFERENCE" "$NATIVE_AU0_WORK" "$LUMA8_HOT_VCL4" \
  --verilator "$VERILATOR" --sources "$LEVEL_HOT_VCL4" "$SIGN_FIRST_VCL4" \
  "$AU0_LUMA8_MAP_VCL4" "$AU0_HOT_CONTEXT_VCL4" "$AU0_MAP_TURNOVER" \
  "$AU0_LEVEL_TURNOVER" "$AU0_RECENT_CONTEXT_WORK"
```
