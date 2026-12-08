# AV1 spatial residual and reconstruction RTL

The quality-path blocks implement the 8-bit square `DCT_DCT` transform, scalar quantization, and inverse reconstruction. They accept live samples and predictors in four-pixel raster groups. The 32×32 luma and 16×16 chroma configurations use the same signed butterfly and banked transpose design. The forward transform subtracts the supplied predictor and emits all coefficients in natural frequency order. The inverse transform consumes dequantized coefficients and adds the supplied output predictor, with exact signed rounding and 8-bit clipping.

`av1_transform_quantize.sv` latches the luma or chroma DC/AC qindices and retained square frequency count at the first input group of each block. It clears coefficients outside that square and carries their coordinates through a three-stage elastic quantizer. The quantizer uses the AV1 8-bit DC and AC steps. It chooses the nearest scalar level and applies the 32×32 dequantization shift where applicable. The block exposes both signed levels for entropy and signed dequantized coefficients for reconstruction. `av1_transform_reconstruct.sv` joins the forward, quantization, and inverse stages for a reconstruction probe.

All streams transfer on a rising edge with `valid` and `ready` asserted. Each block has `SIZE² / 4` groups. Lane 0 is the earliest sample, in the low byte of each packed pixel group. Coefficient and reconstruction coordinate outputs give the first x position and row y for the four lanes. The `last` flag marks the final group. Supply the same prediction for the forward residual and inverse pixel add. The test pads the final picture row by repeating the bottom visible row, then crops the reconstructed output to 1080 lines.

## Verification

Use Verilator, Python 3.11+, a C++ toolchain, and the pinned libaom 3.8.2 static library with the reference C transform symbols. From the repository root, set `BLOCKS` to this directory and `LIBAOM` to the static library. The default suite checks both transform sizes, quantization, reset, and backpressure against independent C reference results.

```sh
python3 "$BLOCKS/test_av1_fdct_square.py" --libaom "$LIBAOM"
```

Set `CAMERA` to the existing 1920×1080 NV12 output of the original-camera P1 FPGA scaler RTL simulation. This command feeds that surface into the forward, quantization, and inverse RTL and emits visible I420. LibAOM checks the reconstructed samples. Score the I420 against the original scaler surface in planar I420 with the [HawkEye quality scorer](../../../tests/score_output_quality.py).

```sh
python3 "$BLOCKS/test_av1_fdct_square.py" --libaom "$LIBAOM" --camera "$CAMERA" --frames 6 \
  --qindex 100 --keep 20 --closed-loop --probe-output "$RUN/reconstructed.i420"
```

`--closed-loop` uses the [RTL DC predictor](../intra/README.md) with two 960×1080 tiles. Within each tile, the bench visits 64×64 superblocks in raster order and the four square transform quadrants in top-left, top-right, bottom-left, bottom-right order. It stores reconstructed RTL pixels, derives the causal top and left borders, and tests the tile mask by supplying the previous tile's left pixels at the second tile boundary. At the cropped bottom, the left border repeats its final visible reconstructed pixel. The reference follows the same order with separate libaom reconstruction storage. Each block checks the predictor, padded reconstruction and nonzero coefficient count. Omitting `--closed-loop` selects the earlier fixed predictor of 128.

For the longer replay, select the 60-frame original-camera scaler capture with `--frames 60 --probe-jobs 4`. Probe jobs run independent frame ranges and plane models, then write the result in presentation order. Use the same capture length for the planar quality reference. [Closed-loop receipt](camera-closed-loop.json)

Add `--scan` to check the quantizer-to-scan handoff against the actual libaom tables. Use `--entropy --libaom-source "$AOM"` to check the joined transform-block skip and coefficient events against libaom's encoder. Both modes preserve the reconstructed pixels. The bench varies backpressure and supplies the tile's border and coefficient context metadata. [Coefficient RTL and range verification](../entropy/README.md)

```sh
"$FFMPEG" -v error -f rawvideo -pixel_format nv12 -video_size 1920x1080 -i "$CAMERA" \
  -frames:v "$FRAMES" -pix_fmt yuv420p -f rawvideo "$RUN/reference.i420"
python3 loadouts/hawkeye/tests/score_output_quality.py --ffmpeg "$FFMPEG" --geometry 1080p \
  --fps 30000/1001 --reference "$RUN/reference.i420" --decoded "$RUN/reconstructed.i420" > "$RUN/score.json"
```

To reuse verified forward outputs for multiple qindices, export the cached coefficients once. The sweep uses software quantization and inverse DCT on the cached RTL coefficients and reports full-position sparsity. `REFERENCE` is the same visible scaler output in planar I420, and `FFMPEG` must include libvmaf.

```sh
python3 "$BLOCKS/test_av1_fdct_square.py" --libaom "$LIBAOM" --camera "$CAMERA" --frames 6 \
  --cache-dir "$RUN/cache"
python3 "$BLOCKS/score_fdct_sweep.py" "$RUN/cache" "$REFERENCE" --libaom "$LIBAOM" --ffmpeg "$FFMPEG" \
  --qindices 64 96 100 128 160
```

The checked-in butterfly schedules and step tables are derived from pinned libaom source. The generation scripts verify their exact input hashes. [libaom notice](LICENSE.libaom) · [AOM patent license](https://aomedia.org/license/patent)

```sh
python3 "$BLOCKS/generate_av1_dct_schedule.py" "$AOM/av1/encoder/av1_fwd_txfm1d.c" \
  "$AOM/av1/common/av1_inv_txfm1d.c" "$BLOCKS/av1_dct_schedule.svh"
python3 "$BLOCKS/generate_av1_qcoeff_tables.py" "$AOM/av1/common/quant_common.c" "$BLOCKS/av1_qcoeff_tables.svh"
```

These results measure diagnostic coefficient and reconstructed-pixel fidelity. The closed-loop run uses testbench-managed reconstructed borders. AV1 mode scheduling, hardware border storage, entropy contexts, tile assembly and bounded egress remain to be joined before scoring a full encoded stream. [Diagnostic receipt](camera-reconstruction.json)

## Transpose banks for the Arria 10 q118 profile

The q120 wide synthesis mapped the eight transform cores to 78,342 direct ALUTs and 106,352 registers with zero block-memory bits. The transpose experiment preserves the conflict-free bank mapping and combines the capture and vector writes into a single synchronous write port per bank. Reads and writes occupy separate states. The M20K request will be checked in synthesis and fit.

The original and staged transforms matched libaom on 332,800 forward coefficients and 327,680 inverse samples at 16×16 and 32×32. Both had the same stall observations and peak no-stall cycles for each size. The paired q118 stage reuses the original camera oracle and exact Linux sources with a new image identity. [Comparison and staged profile](transpose-ram-comparison.json)

```sh
python3 "$BLOCKS/stage_av1_dct_ram.py" "$BLOCKS/av1_dct_square_core.sv" "$RUN/av1_dct_square_core.sv"
python3 "$BLOCKS/test_av1_fdct_square.py" --libaom "$LIBAOM" --verilator "$VERILATOR" \
  --build-jobs 1 --square-core "$RUN/av1_dct_square_core.sv"
python3 "$BLOCKS/../mode/stripe_quality/stage_p1_q118_ram.py" "$Q118_PROFILE" "$Q118_RAM_PROFILE"
```

The butterfly candidate shares one signed add/subtract path, preserves the existing 20-bit wrap before clipping, and leaves unused COPY and nonrotation operand routes inactive. It matched libaom on 332,800 forward coefficients and 327,680 inverse samples across both supported transform sizes. The 32×32 and 16×16 paths took the existing 1,312 and 464 peak unstalled cycles respectively. An isolated Arria 10 synthesis comparison is queued. [Butterfly source and test receipt](butterfly-routes-libaom.json)

```sh
python3 "$BLOCKS/stage_av1_dct_butterfly.py" "$BLOCKS/av1_dct_line.sv" "$RUN/av1_dct_line.sv"
python3 "$BLOCKS/test_av1_fdct_square.py" --libaom "$LIBAOM" --verilator "$VERILATOR" \
  --build-jobs 1 --line-core "$RUN/av1_dct_line.sv"
```
