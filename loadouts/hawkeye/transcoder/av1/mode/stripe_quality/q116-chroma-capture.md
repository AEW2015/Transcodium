# Chroma forward-transform capture

The `f49cd40b` fit moved the worst 125 MHz setup path away from the scaler writer and tile-border enable. Both registered packet-start boundary checks pass all four timing corners with at least **+0.252 ns** setup and **+1.245 ns** hold. TimeQuest found no direct writer-to-border bypass. The shared EOP register binds to the original hard IP port and the tested site, with **+0.131 ns** minimum slack. The new readback operands, byte check and group compare also pass. [Routed path comparison](p1-q116-local-control-composition-routed-paths.json)

The new worst path travels from tile 1 stripe M20K output through the response-word mux, the chroma pixel-minus-predictor operation and the transform’s bank-select write logic to another M20K. The 8.881 ns data delay includes 4.866 ns routing and 2.342 ns source M20K clock-to-output. Its worst slack is **−0.763 ns**, with −123.607 ns total negative slack in the 125 MHz domain. Bank A address and PCIe valid captures still have two negative endpoints each. The fitted `f49cd40b` image remains outside hardware admission. [Exact original full-clip model](p1-q116-local-control-composition-full135-model-result.json)

The opt-in overlay registers four signed nine-bit residuals before the 16-point forward transform’s write mux. The pixel interface can still submit one group per clock while the previous group writes. When the staged final group owns the block, the source interface withholds the next block until the preceding transform output has retired. This preserves the existing quantizer’s first-group settings and avoids a second block counter. Reset clears the pending ownership bit. The core uses its original direct capture for the 32-point luma and inverse transforms.

The exact `f49cd40b` FDCT and quantizer differential matched all 512 groups across ready and stalled tests, including positive and negative endpoint residuals, different per-block qindices and frequency windows, and held input and output transfers. Reset while the final group was pending suppressed the interrupted block, and subsequent blocks matched the control. The ready case retained one group per clock and added one completion clock per block. The four successive completion deltas under the stalled schedule were 0, 1, 3 and 3 clocks. The frame scheduler has 2,040 chroma blocks per tile. Charging one clock for all 4,080 blocks serially would use 0.104% of the 3,906,250-cycle 32 Hz budget. The prior `e0494d26` hard mixer run had 19,331 cycles of margin. The composed replay measures how much of the new latency overlaps with existing source and tile work. [Directed transform receipt](p1-q116-chroma-fdct-capture-directed.json) · [e049 model evidence](p1-q116-local-fences-model-result.json)

The composed `3586d029` source profile adds this register, the exact native Bank A address translation and a raw HIP receive-valid capture. The staging command verifies the two independent leaf receipts, the final parent STA report, and the original six- and 135-picture model receipts. The six-picture camera model matched all submitted ProRes and output AV1 bytes, both stock decoders, all 102 scaler fences, and every prior completion time. It ran at **31.900 modeled fps** with **33.336 ms** worst release-to-host latency and zero 50 ms misses. The hard mixer uses the modified transform with the original worst control picture and memory schedule. It matched all four prior AV1 packets, the two stock decoders and each prior release cycle. The worst picture again took **3,886,919 cycles**, leaving **19,331 cycles** inside the 32 Hz slot. The intrinsic capture latency was fully hidden in these replays. [Bank A and HIP equivalence receipt](p1-q116-f49-bank-address-rx-valid-directed.json) · [Joined model receipt](p1-q116-f49-timing-model-result.json)

The guarded fit requires the exact six-picture native and four-picture mixer receipts. Its additional four-corner audits check stripe M20K to residual, residual to transform M20K, and absence of the direct path on each tile. They also check the new Bank A and PCIe boundaries. The portable audit fixture exercises successful binding, a missing capture register, an old direct bypass and negative slack. Fitted timing for the composed source remains open.

The bounded probe on routed `f49cd40b` bound both primitive register names in the selected tile 1 luma DSP. The cell graph enumerated 67 synchronous edges and exposed no directed internal walk between those two objects. The first ingress query returned a different endpoint handle and stopped before an internal timing query completed. The updated adapter compares exact endpoint names, records mismatches and continues the remaining checks. The guarded timing audit still requires its measured setup and hold paths. [Partial routed DSP probe](p1-q116-f49-packed-dsp-probe-result.json)

The full-clip model links the pinned original compressed fixture and retags the exact q116 oracle to Level 4.1 High. After replay, the sealer binds the result to the measured `f49cd40b` full-clip parent, the original timestamps, both independent decoders, and the expected camera stream and scaler bytes. The harness drives the compressed ProRes upload and journals observed PCIe TX payload bytes. Hardware acceptance still requires a board capture from a timing-qualified image.

```sh
nice -n 17 python3 -B test_q116_chroma_fdct_capture.py \
  "$F49/paired/fit-project" "$CAPTURE_PROOF" --verilator "$VERILATOR"
python3 -B compose_q116_f49_timing.py "$F49" "$NEW_PAIR"
nice -n 17 python3 -B replay_p1_wide_av1.py \
  "$NEW_PAIR" "$CAMERA_PACKETS" "$HIGH_TIER_CAMERA_SIX" "$CAMERA_MODEL" \
  --oracle-receipt "$HIGH_TIER_CAMERA_RECEIPT" --verilator "$VERILATOR" --ffmpeg "$FFMPEG"
nice -n 17 python3 -B replay_q116_coeff_timing_mixer.py \
  "$NEW_PAIR" "$MIXER_NV12" "$MIXER_CONTROL_OBU" "$MIXER_MODEL" \
  --verilator "$VERILATOR" --ffmpeg "$FFMPEG"
tclsh test_audit_q116_chroma_capture.tcl "$CAPTURE_AUDIT_FIXTURE"
bash run_q116_local_controls_fit.sh "$NEW_CAMPAIGN"
```

```sh
nice -n 17 python3 -B replay_p1_wide_av1.py \
  "$NEW_PAIR" "$FULL_CAMERA_FIXTURE" "$FULL_CAMERA_ORACLE" "$NEW_CAMPAIGN/native-prepare-full135" \
  --full-clip --prepare-only --verilator "$VERILATOR" --ffmpeg "$FFMPEG"
nice -n 17 python3 -B replay_p1_wide_av1.py \
  "$NEW_PAIR" "$FULL_CAMERA_FIXTURE" "$FULL_CAMERA_ORACLE" "$NEW_CAMPAIGN/full135" \
  --full-clip --verilator "$VERILATOR" --ffmpeg "$FFMPEG"
python3 -B seal_q116_level41_full135.py \
  "$NEW_CAMPAIGN" "$FULL_CAMERA_FIXTURE" "$ORIGINAL_MOV" "$FULL_CAMERA_RESULT" \
  --local-fence-control "$F49/full135/result.json"
```
