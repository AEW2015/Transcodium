# Overlapped q120 AV1 camera tile

`av1_camera_overlap_tile.sv` starts the Y, Cb and Cr transforms of each leaf together. Each lane keeps its own causal coefficient contexts. The lanes share a tile range writer, which accepts events in Y, Cb, Cr order and retains the same adaptive state as the serial writer. A lane can reconstruct while it waits for the writer. The next leaf starts after all three reconstruction and summary fences retire.

The probe uses one 32×32 luma engine and two 16×16 chroma engines per tile. Its three input interfaces each carry four samples per transfer. The testbench supplies original Blackmagic P1 scaler pixels and previously reconstructed borders. The encoding path creates coefficient events from those pixels, and the test compares every tile byte and visible sample with the independently decoded q120 reference.

The benchmark uses identical handshakes for the serial and overlapped wrappers. The ready run keeps the output interfaces ready. The stall run varies source availability and can hold reconstruction until the summary is accepted or hold the summary until the last reconstructed pixel is accepted. It also stalls the final tile drain. Each transform is timed from its border handshake to its final accepted input group, through the last quantized write, and then independently to reconstruction and coefficient-summary retirement. The interval totals are per-plane sums and may overlap with one another.

## Paired first-frame comparison

Every visible sample and both complete tile payloads matched in all four runs. The values below include the coded tile drain. The fps columns project independent left and right tile engines at 125 MHz using the slower tile.

| Ready pattern | Serial cycles per slower tile | Overlapped cycles per slower tile | Serial fps | Overlapped fps |
| --- | ---: | ---: | ---: | ---: |
| Always ready | 4,811,366 | 3,108,468 | 26.0 | 40.2 |
| Unequal stalls | 4,952,646 | 3,216,772 | 25.2 | 38.9 |

The overlap leaves the average luma stage costs essentially unchanged. In the ready run, the last input to final quantized write took 1,059 cycles per luma block. Final quantization to the last reconstructed pixel averaged 1,056 cycles, and final quantization to the coefficient summary averaged 1,144. In the serial wrapper, Cb starts 2,864 cycles after Y on average and Cr starts 3,737 later. The overlapped wrapper starts both chroma lanes with Y. Their reconstruction can finish while their coefficient events wait for the writer to finish Y and then Cb.

The extended unequal-stall run matched 18,662,400 visible samples and 343,364 payload bytes across six frames, 12 tiles, and 36,720 live transforms. Its worst tile took 3,255,184 cycles including output stalls. At 125 MHz, two independent tile engines project 38.4 fps and leave 651,066 cycles per tile within the 32 fps budget. One engine encoding both tiles serially took up to 6,369,452 cycles per picture. [Verification and cycle receipt](camera-overlap-result.json)

The cycle comparison models complete tiles in Verilator. Hardware deployment needs a source and border scheduler, tile concurrency and packet egress, resource and timing closure, and board measurements.

```sh
python3 loadouts/hawkeye/transcoder/av1/mode/overlap/test_av1_camera_overlap.py \
  "$SCALER_NV12" "$CAMERA_REPLAY_DIRECTORY" "$OVERLAP_RUN" --verilator "$VERILATOR"

"$OVERLAP_RUN/overlap/Vav1_camera_overlap_tb" \
  "$SCALER_NV12" "$CAMERA_REPLAY_DIRECTORY/libdav1d.i420" "$CAMERA_REPLAY_DIRECTORY" 6 stall
```
