# Shared chroma for the q120 AV1 camera tile

`av1_camera_buffered_tile.sv` starts a luma and a chroma transform together. The 16×16 engine processes Cb and Cr consecutively and retains distinct coefficient-neighbor state for the two planes. It sends both streams to a synchronous 512×16 token FIFO. The range writer accepts luma events directly, then drains the queued Cb and Cr events in order. A full FIFO stalls the chroma producer. The luma stream remains independent, so its summary can advance the writer to chroma and release the queue. The leaf fence waits for both engines and an empty FIFO before starting the next mode preamble.

The test runs the same live input and stalled handshakes as the three-plane overlap comparison. It checks all visible reconstructed samples against the independent libdav1d decode and compares each tile byte against the sealed q120 output. A smaller FIFO variant exercises queue backpressure with the same camera input.

The 512-entry run matched 18,662,400 visible samples and 343,364 tile bytes across all six frames under stalls. Its slowest tile took 3,253,727 cycles including output drain, which projects 38.42 fps with two independent tile engines at 125 MHz. The 32-entry stress matched all 3,110,400 visible samples and 56,819 coded tile bytes of the first frame. It exercised 839,115 cycles of chroma FIFO backpressure, and its slowest tile took 3,262,669 cycles. [Camera and queue-stall verification](camera-buffered-result.json)

```sh
python3 loadouts/hawkeye/transcoder/av1/mode/buffered/test_av1_camera_buffered.py \
  "$SCALER_NV12" "$CAMERA_REPLAY_DIRECTORY" "$BUFFERED_RUN" --verilator "$VERILATOR"
python3 loadouts/hawkeye/transcoder/av1/mode/buffered/test_av1_camera_buffered.py \
  "$SCALER_NV12" "$CAMERA_REPLAY_DIRECTORY" "$SMALL_FIFO_RUN" \
  --frames 1 --fifo-capacity 32 --verilator "$VERILATOR"
```

The standalone synthesis deck preserves the default 512-entry FIFO. It checks the exact sources against the completed camera replay receipt when given `--receipt`.

```sh
python3 loadouts/hawkeye/transcoder/av1/mode/buffered/prepare_arria10_synthesis.py \
  "$PROJECT" --receipt "$BUFFERED_RUN/result.json"
cd "$PROJECT"
quartus_syn av1_camera_buffered_tile -c av1_camera_buffered_tile
```

Licensed Quartus Prime Pro 26.3 Build 114 completed synthesis of one tile in 3 minutes 18 seconds with zero errors and five warnings. The 512×16 FIFO inferred 8,192 block RAM bits, 38 combinational ALUTs and 29 registers.

| Resource | One buffered tile from synthesis | Two tiles by arithmetic |
| --- | ---: | ---: |
| Estimated ALMs | 53,263 | 106,526 |
| Combinational ALUTs | 73,662 | 147,324 |
| Registers | 58,233 | 116,466 |
| Block RAM bits | 366,392 | 732,784 |
| Mapped DSP blocks | 210 | 420 |
| Estimated DSP blocks after merging | 206 | 412 |

The fitted P1 baseline used 69,382 ALMs. Subtracting 1,587 ALMs from its fitted legacy encoder hierarchy and adding two buffered tile estimates yields 174,321 ALMs. The additive screen leaves 9,269 ALMs within the device limit of 183,590. The integrated image still needs the verified synchronous borders, a two-tile pixel scheduler, frame and sequence packaging, and a fit with routed timing. The native replay must check that the decoder and scaler can feed the tile pair while the previous picture encodes, then measure sustained board throughput. [Buffered synthesis receipt](camera-buffered-arria10-synthesis.json) · [P1 fitted baseline](../../../../../../benchmarks/hawkeye/blackmagic-lt-p1-aw-hip-fit.json) · [Synchronous borders](../borders/README.md)
