# Sony native UHD I picture

The replay feeds each of the eight original RBSP slices of Sony AU 0 into one decoder instance per stall schedule. Slice starts are row-aligned and retain their absolute macroblock addresses. Each starts from its own original CABAC offset and QP, clears previous-slice neighbor availability, and finishes on its real asserted terminate bin. The test checks the exact cumulative CABAC state at every native macroblock and explicitly checks slice-relative top availability and absolute picture-column boundaries. [First complete slice](../native_first_slice/sony-native-first-slice.json)

The RTL surface writer places each accepted luma, Cb, and Cr sample at its absolute I420 address. It rejects duplicate writes and incomplete coverage. The finished 3840×2160 surface is hashed in planar order and compared to the pinned stock FFmpeg frame at native PTS 2002. The standalone CABAC model uses only original compressed data and checks decoded macroblock classes and terminate bins against the independent FFmpeg entropy trace. [Pinned first-picture software reference](../../reference/sony-first-i-picture.json) · [Native whole-picture verification](sony-native-i-picture.json)

## Reproduce

Generate the independent first-picture reference and native first-slice replay first. Their private outputs supply the pinned stock frame, native FFmpeg macroblock trace, and pinned CABAC table sources. Pass the original native Annex B fixture, PPS header trace, and checked source syntax metadata.

```sh
python3 loadouts/hawkeye/transcoder/avc_uhd/syntax/native_picture/test_sony_native_i_picture.py \
  "$PRIVATE_PICTURE" "$PRIVATE_FFMPEG_REFERENCE" "$PRIVATE_FIRST_SLICE" "$SONY_ANNEXB" \
  "$FFMPEG_HEADER_TRACE" "$QP_SEAMS" "$I_SYNTAX_VECTORS" --verilator "$VERILATOR"
```

The comparison covers one complete original UHD I picture in simulation. The clip's inter pictures and the integrated FPGA decode, scaling, and encode route remain separate acceptance gates.
