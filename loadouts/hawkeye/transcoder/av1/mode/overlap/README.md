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

## Arria 10 synthesis probe

The standalone deck stages the exact overlap top and checks each synthesis source against the camera verification receipt. The target is the HawkEye `10AX048E4F29E3SG`. The project uses two Quartus synthesis threads and an 8 ns codec clock constraint. The QSF declares the live tile ports as virtual for the probe. The synthesis report counts 1,895 logical I/O bits, which become internal interfaces in the P1 composition.

```sh
python3 loadouts/hawkeye/transcoder/av1/mode/overlap/prepare_arria10_synthesis.py "$PROJECT"
cd "$PROJECT"
quartus_syn av1_camera_overlap_tile -c av1_camera_overlap_tile
```

Run the command in a Quartus Prime Pro 26.3 environment with a valid Arria 10 license. Build 114 completed in 3 minutes 18 seconds with zero errors and seven warnings. Quartus reported three neighbor RAMs with inferred forwarding and constant bits in the reconstruction coordinates.

| Resource | One tile from synthesis | Two tiles by arithmetic |
| --- | ---: | ---: |
| Estimated ALMs | 66,232 | 132,464 |
| Combinational ALUTs | 91,689 | 183,378 |
| Registers | 70,447 | 140,894 |
| Block RAM bits | 374,520 | 749,040 |
| Mapped DSP blocks | 282 | 564 |
| Estimated DSP blocks after merging | 277 | 554 |

The existing P1 image used 69,548 fitted ALMs. Adding both standalone tile estimates gives 202,012 ALMs before replacing the old codec or accounting for integrated packing. That is 18,422 over the 183,590 ALMs available to Quartus on the target. The two raw resource measurements establish an area risk for the full board build. The board build also needs shared source and reconstructed-border scheduling, frame and sequence framing, and integration with the P1 ProRes decoder, scaler, PCIe, DDR and packet retirement paths. [Synthesis receipt](camera-overlap-arria10-synthesis.json) · [Existing P1 fit](../../../../../../benchmarks/hawkeye/prores-av1-1080-native-write-range-v6-fit.json) · [Arria 10 resource limits](https://docs.altera.com/r/docs/683332/current/arria-10-device-overview/maximum-resources?tocId=pAmQHXc65jSnZZtMwh5z8w)

One shared 16×16 engine for Cb and Cr could remove a subtree that currently costs about 18,300 combinational ALUTs, 12,429 registers and 72 mapped DSP blocks per tile. It would retain separate chroma neighbor state and buffer both planes' events until the writer reaches them. The six-picture trace peaked at 257 combined chroma events per leaf. A bounded 512-entry queue with producer backpressure is a starting point for a new RTL comparison. The luma reconstruction subtree also uses 44,191 registers and maps zero block RAM bits. An explicit synchronous bank for transform scratch is a second area candidate. Compare the smaller designs on the original camera bytes and run standalone mapping before a full two-tile fit.
