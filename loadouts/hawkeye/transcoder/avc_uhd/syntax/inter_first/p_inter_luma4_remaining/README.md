# Remaining Sony AU3 P slices

The [picture inventory](../p_slice_restart/sony-p-picture-vcl-inventory.json) identifies the final five source VCLs of the original Sony AU3 P picture. The replay accepts each complete source payload at its actual CABAC restart and keeps absolute picture coordinates. Each run checks its positive terminate bin, all predictor and reconstructed samples, and the effective four-way luma coded-block flags.

| Zero-based VCL index | Macroblocks | Coded inter luma 4×4 macroblocks | Intra macroblocks |
| ---: | --- | ---: | --- |
| 3 | 12000–16079 | 209 | 12240 |
| 4 | 16080–20159 | 197 | 16327, 17044 |
| 5 | 20160–24239 | 47 | |
| 6 | 24240–28319 | 41 | |
| 7 | 28320–32399 | 14 | |

MB12240 occupies the left picture edge. Its source has an available upper line and unavailable west samples. The replay checks the directional availability flags and compares available samples against FFmpeg. The intra pixel and mode workers publish the new edge for the next macroblocks.

Build the pinned [picture oracle](probe_p_remaining_slices.py) once, then reuse its trace across independently checked VCLs. Each run creates its own work directory and uses one compiler worker. The original fixture, headers, access units, and AU0 reference follow the [slice restart instructions](../p_slice_restart/README.md).

```sh
python3 probe_p_remaining_slices.py "$picture_oracle_work" "$ffmpeg_8_archive" "$initial_native_access_units"

python3 test_sony_remaining_p_slice.py "$work/vcl-3" "$sony_fixture" "$headers" \
  "$initial_native_access_units" "$au0_i420" --oracle-work "$picture_oracle_work" \
  --ffmpeg "$ffmpeg" --verilator "$verilator" --slice-index 3
```

[VCL 3](sony-p-vcl-3-complete.json) matches all 1,566,720 reconstructed YUV samples per stall schedule, including MB12240 at the left edge. Both schedules retire the positive terminator at 225,154 bits with range and offset 469 and accept all 28,145 original CABAC bytes. The inter path issues 24,220,960 reference reads per run, taking 52,350,245 and 123,928,548 model cycles. The x0 intra block takes 1,370 and 1,697 cycles.

[VCL 4](sony-p-vcl-4-complete.json) matches all 1,566,720 reconstructed YUV samples per schedule. MB16327 and MB17044 each match all 75 available causal edge samples, 14 residual slots and 384 reconstructed samples. Subsequent macroblocks read back 64 published edge samples for each intra block. Both schedules retire the positive terminator at 227,204 bits and accept all 28,401 original CABAC bytes. Each run issues 23,814,688 reference reads and takes 51,525,630 and 121,880,054 inter model cycles, respectively.

[VCL 5](sony-p-vcl-5-complete.json) matches all 1,566,720 reconstructed YUV samples per schedule. Both schedules retire the positive terminator at 160,807 bits and accept all 20,101 original CABAC bytes. Each run issues 25,991,232 reference reads and takes 55,830,716 and 132,655,859 inter model cycles, respectively.

[VCL 6](sony-p-vcl-6-complete.json) matches all 1,566,720 reconstructed YUV samples per schedule. Both schedules retire the positive terminator at 172,160 bits and accept all 21,520 original CABAC bytes. Each run issues 24,985,728 reference reads and takes 53,762,202 and 127,564,456 inter model cycles, respectively.

[VCL 7](sony-p-vcl-7-complete.json) matches all 1,566,720 reconstructed YUV samples per schedule. Both schedules retire the positive terminator at 143,570 bits and accept all 17,947 original CABAC bytes. Each run issues 25,267,712 reference reads and takes 54,292,547 and 128,933,960 inter model cycles, respectively.

The [complete AU3 picture receipt](sony-p-complete-picture.json) combines all eight native VCL proofs. Each stall schedule covers MB0 through MB32399 and matches 12,441,600 UHD I420 samples. The eight positive terminators consume all 184,341 original CABAC payload bytes. The source picture includes 529 inter macroblocks with coded 4×4 luma and 10 I_8×8 macroblocks. Run `python3 summarize_sony_p_picture.py` to recompute the receipt. The full-picture replay now exercises all eight starts and assembles the raster on one RTL instance.
