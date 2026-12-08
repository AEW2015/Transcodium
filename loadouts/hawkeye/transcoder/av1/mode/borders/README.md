# Synchronous q120 predictor borders

`av1_camera_tile_autoborders.sv` supplies all three predictor borders to the overlapped camera tile. Each plane captures predictor edges from accepted reconstruction transfers and issues its border when the encoder requests the next block. The external interface retains the source samples, reconstructed samples, summary and coded byte streams.

`av1_camera_border_store.sv` uses one synchronous read per block from a 30-column store of the last reconstructed row. It writes a column entry when that block's last visible row completes. Two small left-edge registers cover the even and odd block rows within each raster-ordered 64×64 superblock. The top and left tile boundaries gate stale entries. On the last block row, the visible luma height is 24 of 32 lines and the visible chroma height is 12 of 16. The store extends the left border by repeating the final visible sample.

Across six original Blackmagic P1 scaler pictures, every one of 36,720 live borders matched the externally computed checker, including 1,080 clipped-bottom cases. All 18,662,400 visible decoder-reference samples and 343,364 coded tile bytes also matched. The worst complete tile took 3,255,738 simulated cycles with deliberate stalls, close to the overlap result with external border supply. The independent testbench still schedules source pixels. [Border and tile verification](camera-autoborders-result.json) · [Overlap reference](../overlap/camera-overlap-result.json)

```sh
python3 loadouts/hawkeye/transcoder/av1/mode/borders/test_av1_camera_autoborders.py \
  "$SCALER_NV12" "$CAMERA_REPLAY_DIRECTORY" "$BORDER_RUN" --verilator "$VERILATOR"
```
