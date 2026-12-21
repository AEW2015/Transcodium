# Sony first native inter macroblocks

The first original B and P macroblocks are both unweighted, single-list 16×16 predictions against the previously verified RTL I420 surface at POC 0. The POC numbers in this table are relative to that I picture. [Verified native I picture](../native_picture/sony-native-i-picture.json)

| Source | Prediction | Native motion vector in quarter-luma units | Bits, range, offset after MVD | Coded pattern | Reconstruction QP |
| --- | --- | --- | --- | --- | --- |
| AU 1, PTS 0, POC −2 | B L1, ref 0 | (78, −6) | 36, 296, 188 | 23 | 19 |
| AU 3, PTS 5005, POC 3 | P L0, ref 0 | (0, 0) | 13, 398, 187 | 15 | 18 |

The independent arithmetic check replays the original skip and type bins and reproduces the existing post-type boundary. Both cases have one active reference, so ref index zero is implied. The first macroblock has neither the top nor left motion-vector predictors available, so the final vector equals the decoded MVD. The test compares all 768 Y, Cb, and Cr predictor samples from the exact RTL I420 reference to FFmpeg's output before residual addition. [Native motion and sample receipt](sony-first-inter.json) · [Verified P/B type syntax](../pb-mb-type-result.json)

The P case exercises the unweighted integer copy path. The B vector exercises diagonal half-sample luma filtering, fractional chroma, and reads clamped above the picture. Both source macroblocks carry nonzero 8×8-transform residuals. Reconstructing either macroblock requires the original inter coded-pattern and QP syntax, luma coefficients, B-picture chroma DC, and residual addition. Keep the parser's partition, motion, and residual ready/valid state independent of reference handle acquisition and native pixel reads.

## Reproduce the source oracle

Use the original Annex B fixture, its FFmpeg header trace, the verified P/B type replay's private vector file, the private complete RTL I-picture output, and the pinned FFmpeg 8.0 source archive.

```sh
python3 loadouts/hawkeye/transcoder/avc_uhd/syntax/inter_first/sony_inter_prediction.py \
  "$PRIVATE_INTER" "$SONY_ANNEXB" "$FFMPEG_HEADER_TRACE" "$PRIVATE_TYPE/pb-first-macroblocks.txt" \
  "$PRIVATE_I_PICTURE" "$FFMPEG_8_SOURCE_ARCHIVE"
```
