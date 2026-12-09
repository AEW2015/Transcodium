# Original Sony AU0 picture publication

`avc_uhd_au0_picture_surface` joins eight existing native slice writers to one Bank A write stream. It assigns each decoder lane a fixed non-overlapping macroblock row range. A lane reports success only after it consumes the expected raster, receives a positive decoder termination for its exact first and last macroblocks, and retires every accepted DDR B. The picture reports only after all eight lanes have retired. [Native AU0 decoder receipt](../../syntax/native_picture/sony-native-i-picture.json) · [Live VCL1 writer](../au0_live_publication/README.md)

| VCL | Inclusive macroblock range | Macroblock rows | DDR writes and B retirements |
| --- | ---: | ---: | ---: |
| 1 | 0–3839 | 0–15 | 46,080 |
| 2 | 3840–7919 | 16–32 | 48,960 |
| 3 | 7920–11999 | 33–49 | 48,960 |
| 4 | 12000–16079 | 50–66 | 48,960 |
| 5 | 16080–20159 | 67–83 | 48,960 |
| 6 | 20160–24239 | 84–100 | 48,960 |
| 7 | 24240–28319 | 101–117 | 48,960 |
| 8 | 28320–32399 | 118–134 | 48,960 |

The shared write arbiter holds AW and W on one owner until both handshakes complete. Each B must match the lane, the frame's four-bit AXI epoch tag, and an outstanding lane credit. An unowned B poisons the picture and quarantines the port while valid responses can still drain. Use a synchronously observed frame epoch on the decoder inputs. A new start requires the upstream `memory_idle` guarantee that old writes and B responses are drained or flushed, including after reset and before any AXI tag reuse. Changing the current epoch invalidates a held or pending result immediately. Its old lanes may finish draining, or the shared reset and memory quiescence boundary can release the canceled work.

The replay repacks the sealed native RTL capture using the original transform modes for all 32,400 macroblocks. The native slice status stimulus comes from the sealed original termination inventory. The DDR scoreboard checks ownership, payload, uniqueness and complete coverage for all **12,441,600 stock I420 bytes**. No compressed stream is fed to this fixture. The model covers the eight real writers, write arbiter and publication fence. [Independent Sony AU0 reference](../../reference/sony-first-i-picture.json)

| Write-service schedule | Cycles to report | Peak pending B | Reordered B across slice IDs |
| --- | ---: | ---: | ---: |
| Ready | 983,418 | 1 | 0 |
| Stalled AW/W, B and input | 1,323,648 | 19 | 223,541 |

Under stalls the replay holds the final B for 41 clocks and independently withholds one positive terminate until after that B. It checks late duplicate slice boundaries and nonpositive termination after the full byte raster, a B failure, a stale B for a lane with a pending new-epoch write, an invalidated held result, and reset with a B outstanding. The next admitted picture must use the clean memory boundary. The report follows the final required event by two or three modeled clocks. The cycle totals measure write service with supplied decoder blocks. Live eight-decoder cadence and routed hardware remain open. [Sealed fence receipt](sony-au0-picture-surface-fence.json)

From this directory, use the [native AU0 replay](../../syntax/native_picture/README.md#reproduce) for the RTL capture and vectors and the independent stock reference for the checker. The output directory must be new.

```sh
ionice -c3 nice -n 17 python3 replay_au0_picture_surface.py \
  "$NATIVE_AU0_WORK/rtl-gaps-3.i420" "$PRIVATE_FFMPEG_REFERENCE/stock.i420" \
  "$NATIVE_AU0_WORK/private-picture-vectors.txt" "$AU0_PICTURE_FENCE" --verilator "$VERILATOR"
```
