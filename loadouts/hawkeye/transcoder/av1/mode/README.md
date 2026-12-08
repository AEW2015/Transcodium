# Fixed q120 AV1 camera tile

`av1_dc_mode_intervals.sv` generates the adaptive inverse-CDF intervals before each leaf’s coefficients. The profile is AV1 Main, 8-bit 4:2:0, 1920×1080, shown keyframes, two 960-pixel tiles, and 64×64 superblocks split into 32×32 leaves. Each tile contains 255 superblocks and 1,020 leaves. The lower block of the last superblock row has 24 visible luma lines. Its half-height partition test still falls inside the frame, so the 32×32 `PARTITION_NONE` uses the full alphabet.

The leaf syntax writes `skip_txfm=0`, luma DC, chroma DC, and `use_filter_intra=0` in that order. The sequence enables filter intra and the 32×32 chroma mode alphabet includes CfL. The frame uses `TX_MODE_LARGEST`, reduced transform set, zero loop filtering, and no screen tools, segmentation, delta-Q, CDEF or restoration. The luma 32×32 intra transform uses DCT_DCT and has no transform-type symbol. The range coder receives one 32×32 Y, one 16×16 Cb and one 16×16 Cr transform per leaf.

`av1_dc_camera_tile_writer.sv` starts each leaf’s mode syntax automatically. Supply Y, Cb and Cr coefficient events in that order while `coeff_block_active` is high. `block_x` and `block_y` identify the tile-local 32×32 leaf in superblock raster order. For each transform, start with its transform-block skip event. Assert `coeff_block_finish_valid` after the last Cr event, with `in_valid` low, and hold it through acceptance. The block finish fence waits for the coefficient CDF to retire its pending symbol. Mode and coefficient intervals feed one existing tile range writer, so the arithmetic state spans every leaf in a tile. The final block drains the completed bytes through `out_valid/ready`. Each `tile_init_valid/ready` transfer reinitializes the independent CDFs.

## Six-frame Blackmagic replay

The standalone interval test uses the pinned libaom 3.8.2 default probabilities, context helpers and adaptive update to compare 16,065 intervals over three complete tiles, including disabled adaptation, reinitialization and 24,094 stalled interval cycles.

The camera test takes the actual 3,268,368 accepted RTL coefficient events from the original Blackmagic P1 scaler study. The RTL writes the partition and mode syntax, updates both CDF banks, range-codes all 12 tile payloads and joins the generated frame prefixes and tile payloads into six frame OBUs. The testbench replays the coefficient events and supplies the sequence and temporal-delimiter OBUs plus the independently parsed frame configuration. Both libdav1d and libaom decode all 18,662,400 visible I420 bytes exactly to the prior RTL closed-loop reconstruction. The clipped bottom context uses six of eight luma entries and three of four chroma entries from the left, giving the complete above edge the deciding vote when signs oppose. [Replay receipt](camera-tile-result.json) · [Original scaler rate study](../entropy/rate/README.md) · [Cropped neighbor regression](../entropy/neighbors/coeff-neighbors-result.json)

| Measurement | Result |
| --- | ---: |
| Duration at 30,000/1,001 fps | 0.2002 s |
| VMAF v0.6.1 mean / p05 | 91.27 / 90.27 |
| PSNR Y / U / V | 39.78 / 44.61 / 45.11 dB |
| Elementary bitrate | 13.73 Mb/s |
| Largest tile | 29,122 B |
| Largest frame OBU | 57,677 B |
| Largest complete packet | 57,692 B |
| Worst serial two-tile writer cycles, including stalled output drain | 2,808,139 |

The cycle count covers the tile writer with supplied coefficients. Live transform and border integration, sequence and temporal-delimiter generation, FPGA fit, byte egress and measured board throughput are remaining integration work.

Quartus 26.3 passed standalone analysis and elaboration for `av1_dc_camera_tile_writer` on the HawkEye Arria 10 with zero errors and warnings. The project includes the mode generator, coefficient CDF and its defaults, and the ProRes/HEVC recipe's `av1_tile_range_writer.sv`. [Arria 10 elaboration receipt](camera-tile-elaboration.json)

## Reproduce

Run without camera options for the standalone interval comparison. For the full replay, create the private q120 traces with the [closed-loop rate driver](../entropy/rate/README.md) and use the matching all-key reference from the [frame-prefix test](../prefix/README.md). `SCALER_I420` holds the corresponding six visible P1-scaled frames for the VMAF scorer.

```sh
python3 loadouts/hawkeye/transcoder/av1/mode/test_av1_dc_camera_tile.py "$RUN" \
  --libaom-source "$AOM_SOURCE" --libaom-build "$AOM_BUILD" --verilator "$VERILATOR" \
  --ffmpeg "$FFMPEG" --camera-obu "$Q120_HEADER_REFERENCE" \
  --capture-directory "$PRIVATE_CAPTURE_DIRECTORY" --scaler-i420 "$SCALER_I420"
```
