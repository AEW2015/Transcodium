# AVC PPS scaling-list reader

`avc_pps_scaling_lists.sv` decodes the eight explicitly supplied scaling lists in a progressive 4:2:0 PPS with the 8×8 transform enabled. It consumes MSB-first RBSP bits starting at `pic_scaling_list_present_flag[0]`, immediately after `pic_scaling_matrix_present_flag`. It decodes signed Exp-Golomb deltas, wraps sums modulo 256 and repeats the last weight when the next scale becomes zero after the first entry. A list-presence bit of zero and a list that requests the standard default matrix each return a distinct error for the caller to handle. [ITU-T H.264 scaling-list syntax, §7.3.2.1.1.1](https://www.itu.int/rec/dologin_pub.asp?id=T-REC-H.264-202108-S%21%21PDF-E&lang=e&type=items#page=67)

The ready/valid output provides the list number, scan index, raster index and weight. The first six lists are 4×4 and the last two are 8×8. Use `weight_raster_index` to write the matrix for inverse coefficient scaling. The status reports the exact number of list bits consumed. A successful status leaves the next PPS field unread. An accepted `bit_last` followed by a need for more list bits returns a truncated status. The caller can stage the emitted weights and commit the matrix bank on successful status. [ITU-T H.264 inverse scaling-list scans, §§8.5.6–8.5.7](https://www.itu.int/rec/dologin_pub.asp?id=T-REC-H.264-201201-S%21%21PDF-E&lang=e&type=items#page=199)

Verilator matched all 224 scan and raster weights for each of the original Sony PPS IDs 2 and 3 against FFmpeg’s `trace_headers`. Their scaling-list sections start at RBSP bits 22 and 24 and consume 770 and 840 bits respectively. Seven directed cases cover wrap and repeat, signed limits, malformed deltas, missing and default lists, and input truncation. The harness applies backpressure to both the weight and status outputs. [Verification receipt](result.json)

```sh
python3 loadouts/hawkeye/transcoder/avc_uhd/scaling/verify_scaling_lists.py \
  "$SONY_FIXTURE" "$INGRESS_REPLAY/ffmpeg-trace.log" \
  "$SCRATCH/sony-scaling" --verilator "$VERILATOR"
```

`SONY_FIXTURE` and `INGRESS_REPLAY` are produced by the native AVC packaging and ingress tests. [Ingress replay](../ingress/README.md)

`avc_sony_weight_store.sv` stages a complete set for PPS 2 or 3 and publishes it between pictures. It rejects invalid coordinates, duplicate positions and incomplete writes without replacing the active bank. A slice lookup reads by PPS ID, list number and raster position. Simulation compared all 448 original weights and exercised invalid writes, replacement and read backpressure.

```sh
python3 loadouts/hawkeye/transcoder/avc_uhd/scaling/test_sony_weight_store.py \
  "$INGRESS_REPLAY/ffmpeg-trace.log"
```
