# Sony UHD H.264 short-term references

`avc_uhd_reference_pictures.sv` retains up to two reconstructed progressive reference pictures. P slices take the highest wrapped `PicNum`. B slices use signed POC to order past and future pictures. When both short-term references fall on the same side of the current POC, the initial lists are identical, so the second reference becomes list 1 entry zero. A single reference can appear in both lists. Non-IDR short-term references use sliding-window marking based on the lowest wrapped `FrameNum`. [H.264, sections 8.2.4.1, 8.2.4.2, and 8.2.5.3](https://www.itu.int/rec/T-REC-H.264)

The Sony trace has 435 progressive POC type 0 pictures with four-bit `frame_num`, five-bit POC LSB, two short-term references, and one active reference in each applicable list. It uses default lists, spatial B direct prediction, and sliding-window marking. Its 15 IDRs use short-term marking and preserve prior display output. The other 14 I pictures use ordinary short-term publication. The profile requires default reference lists, progressive frames, no weighted prediction, and no adaptive or long-term marking. [Comparison receipt](comparison.json)

## Decoder handoff

1. Submit one picture header after parsing and POC reconstruction. Use slice classes `0` for P, `1` for B, and `2` for I. Assert `in_profile_ok` only after the caller verifies the profile flags and POC result. Supply a unique decode tag and a writable surface distinct from live reference handles.
2. Accept `plan_valid` when the reconstruction stage can retain its selected handles and signed POCs. `plan_list_valid[0]` selects list 0 and `[1]` selects list 1. `plan_error` rejects the request before any decode is active. Hold the reference handles through all slices of that picture.
3. Complete the same tag after reconstruction and the final memory fence. A matching fenced success reports status `0` and can publish the current reference. A matching fenced decode failure reports `1` and preserves existing references. An unfenced completion (`2`) or wrong tag (`3`) preserves the active transaction, so send the matching fenced completion after the report handshake.
4. Track `report_retired_valid` as the release of up to two DPB holds. A successful IDR retires both previous reference entries when both are live. A full sliding window retires one entry in report lane 0. Display and scaler leases remain with their own owner. Reset clears logical DPB and transaction state, so the surrounding reset sequence must already account for in-flight memory operations and surface leases.

## Reproduce the comparisons

Use Python 3.11, Verilator, Make, and a C++ compiler. The directed test covers every distinct four-bit reference frame-number pair and every current frame number for the P-list head. It also covers signed B ordering, identical-list swapping, IDR retirement, failed fences, wrong tags, and output backpressure.

```sh
reference=loadouts/hawkeye/transcoder/avc_uhd/reference
python3 "$reference/test_reference_pictures.py" "$DIRECTED"
python3 "$reference/test_reference_pictures.py" "$SONY" --clip "$CLIP" \
  --packet-manifest "$PACKETS/packet_manifest.json" --ffmpeg "$FFMPEG"
```

Use fresh directories for `DIRECTED` and `SONY`. The Sony comparison checks all eight slice headers per original access unit and derives frame POC from verified packet timestamps. It compares RTL list selection against the standard's sorting rules and checks the reference set after each picture against stock FFmpeg's single-threaded `-debug mmco` snapshots. Both sets run with and without output stalls. [Comparison receipt](comparison.json) · [FFmpeg reference debug output](https://ffmpeg.org/doxygen/trunk/h264__refs_8c_source.html#l00216)

Standalone Quartus analysis and elaboration passed on the Arria 10 target with zero errors and warnings. The tests exercise reference metadata and surface ownership. Pixel reconstruction, motion compensation, and end-to-end hardware decode remain separate. [Elaboration receipt](elaboration.json)
