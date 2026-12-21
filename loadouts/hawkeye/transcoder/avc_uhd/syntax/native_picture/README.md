# Sony native UHD I picture

The replay feeds each of the eight original RBSP slices of Sony AU 0 into one decoder instance per stall schedule. Slice starts are row-aligned and retain their absolute macroblock addresses. Each starts from its own original CABAC offset and QP, clears previous-slice neighbor availability, and finishes on its real asserted terminate bin. The test checks the exact cumulative CABAC state at every native macroblock and explicitly checks slice-relative top availability and absolute picture-column boundaries. [First complete slice](../native_first_slice/sony-native-first-slice.json)

The RTL surface writer places each accepted luma, Cb, and Cr sample at its absolute I420 address. It rejects duplicate writes and incomplete coverage. The finished 3840×2160 surface is hashed in planar order and compared to the pinned stock FFmpeg frame at native PTS 2002. The standalone CABAC model uses only original compressed data and checks decoded macroblock classes and terminate bins against the independent FFmpeg entropy trace. [Pinned first-picture software reference](../../reference/sony-first-i-picture.json) · [Native whole-picture verification](sony-native-i-picture.json)

The original first IDR VCL also passes through the joined Annex B framer, header parser and native reconstruction. It matches the stock 3840×256 strip under two schedules and checks rejection of an absent PPS and premature payload end. [Live first-VCL ingress](ingress_handoff/README.md)

## Reproduce

Generate the independent first-picture reference and native first-slice replay first. Their private outputs supply the pinned stock frame, native FFmpeg macroblock trace, and pinned CABAC table sources. Pass the original native Annex B fixture, PPS header trace, and checked source syntax metadata.

```sh
python3 loadouts/hawkeye/transcoder/avc_uhd/syntax/native_picture/test_sony_native_i_picture.py \
  "$PRIVATE_PICTURE" "$PRIVATE_FFMPEG_REFERENCE" "$PRIVATE_FIRST_SLICE" "$SONY_ANNEXB" \
  "$FFMPEG_HEADER_TRACE" "$QP_SEAMS" "$I_SYNTAX_VECTORS" --verilator "$VERILATOR"
```

Prepare the native Annex B fixture and a fresh header trace. Use the same trace for the independent FFmpeg reference and the capture replay. Each command below uses one build worker. [Fixture and header trace commands](../inter_first/reconstruct/README.md#reproduce)

```sh
python3 loadouts/hawkeye/transcoder/avc_uhd/reference/verify_sony_first_i_picture.py \
  "$PRIVATE_FFMPEG_REFERENCE" "$SONY" "$SONY_ANNEXB" "$FFMPEG_HEADER_TRACE" "$FFMPEG_8_ARCHIVE" \
  --ffmpeg "$FFMPEG" --jobs 1
python3 loadouts/hawkeye/transcoder/avc_uhd/syntax/native_picture/reproduce_sony_native_i_picture.py \
  "$PRIVATE_PICTURE" "$PRIVATE_FFMPEG_REFERENCE" "$SONY_ANNEXB" "$FFMPEG_HEADER_TRACE" \
  "$FFMPEG_8_ARCHIVE" --verilator "$VERILATOR"
```

The fresh-trace replay checks the AU0 header bits against the original NAL units, regenerates the eight CABAC starts, and requires the sealed slice boundaries, compiled RTL source hashes, and both simulation observations. Each verified capture has a matching `sony-native-i-picture-reproduction-gap-N.json` proof containing the current header-log and stock-binary checksums. The accepted RTL pixels are written to `rtl-gaps-0.i420` and `rtl-gaps-3.i420` in the private output directory.

The comparison covers one complete original UHD I picture in simulation. The clip's inter pictures and the integrated FPGA decode, scaling, and encode route remain separate acceptance gates.
