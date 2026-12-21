# Live q120 AV1 camera tile

`av1_dc_live_camera_tile.sv` connects the 32×32 luma and 16×16 chroma DC prediction, transform, quantization, reconstruction and coefficient event engines to the adaptive q120 camera tile writer. The writer supplies tile-local coordinates and the wrapper requests Y, Cb and Cr in order for every leaf. The coefficient neighbors retire from live nonzero and signed DC summaries, including visible-unit sign weighting on the partial bottom row. The writer receives the live entropy event handshakes inside the wrapper.

Initialize the tile through `tile_init_valid/ready`. Supply the request’s `top_border` and `left_border` through `border_valid/ready`, then send four row-major source pixels per `pixel_valid/ready` transfer with the leftmost sample in the low byte. The exposed `block_x`, `block_y`, and `block_plane` ports identify each request. The RTL derives tile-edge availability from the coordinates. Extend the bottom source and left border by repeating their last visible row or sample. A plane fence waits for both reconstructed pixels and its coefficient summary. The last plane releases the leaf, and the last leaf starts the coded tile drain.

The replay sends original 1080p Blackmagic P1 scaler NV12 samples and builds each predictor border from earlier accepted RTL reconstruction. It uses the sealed q120 replay’s libdav1d samples and tile payloads as comparison data. The input side receives no captured coefficient events. Independent reconstruction, summary, and byte stalls exercise both block retirement orders. [Reference replay](../README.md)

Across six frames, all 18,662,400 visible samples and 343,364 payload bytes matched the reference through 36,720 live transforms and 12 complete tiles. The run covered 236 opposing neighbor signs at the clipped bottom. Reconstruction retired first on 8,955 blocks and the summary retired first on 27,765. [Live verification receipt](live-camera-tile-result.json)

The worst sampled frame required 9,833,236 simulation cycles for one wrapper to encode and drain both tiles under deliberate stalls. The slower tile in the sample required 4,985,607 cycles on its own. At 125 MHz those cycle budgets correspond to 12.7 fps for one serial wrapper and 25.1 fps with two independent tile wrappers. The 30 fps target at 125 MHz allows about 4.17 million cycles per frame, so the parallel design also needs fewer cycles per tile.

The wrapper covers the tile datapath. A camera deployment still needs an on-FPGA source and reconstructed-border scheduler, two-tile frame assembly with sequence and temporal-delimiter bytes, a board fit and a hardware throughput measurement.

The exact live tile passed standalone Arria 10 analysis and elaboration with zero errors and warnings. Stage it with `scan/prepare_arria10_fit.py --live-camera` and run `quartus_syn av1_dc_live_camera_tile --analysis_and_elaboration` in the staged project. [Arria 10 receipt](live-camera-tile-elaboration.json)

```sh
python3 loadouts/hawkeye/transcoder/av1/mode/live/test_av1_dc_live_camera_tile.py \
  "$SCALER_NV12" "$CAMERA_REPLAY_DIRECTORY" "$LIVE_RUN" --frames 6 --verilator "$VERILATOR"
```
