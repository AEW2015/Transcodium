# Sony native P and B inter macroblock reconstruction

The joined RTL consumes the original CABAC bytes for macroblock 0 of Sony AU 1 and AU 3. Skip, type, MVD, coded block pattern, transform size, QP, residual and the zero end-of-slice bin share one arithmetic decoder and context bank. The decoded motion vector drives prediction, and the original residuals drive reconstruction with the active inter scaling matrices and chroma QP offsets. The tested 16×16 partitions each use one unweighted reference at POC 0. [Original motion replay](../mvd/sony-live-mvd-motion.json) · [Joined reconstruction receipt](sony-native-inter-reconstruction.json)

| Decode AU | Slice and POC | Quarter-luma MV | CBP | Luma QP | Nonzero levels | Exact reconstructed pixels |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | B, −2 | (78, −6) | 23 | 19 | 10, including one Cb DC | 384 |
| 3 | P, 3 | (0, 0) | 15 | 18 | 9 luma | 384 |

Both the unstalled schedule and the three-cycle gap schedule compare all 28 residual block records and 768 reconstructed Y, Cb and Cr samples. FFmpeg 8.0 instrumentation provides arithmetic checkpoints, signed levels and pre-deblock pixels. Unmodified FFmpeg independently produces the same reconstructed pixels. The source disables deblocking in both slices. The test regenerates the AU 0 reference picture from the original bytes and verifies its SHA-256 against the prior full RTL I-picture result. [Full I-picture receipt](../../native_picture/sony-native-i-picture.json)

This milestone covers the two original slice-start macroblocks in simulation. Subsequent inter macroblocks, chroma AC in inter macroblocks, additional partition types, reference-list and surface ownership, full P/B picture reconstruction, and HawkEye throughput remain separate acceptance work.

## Reproduce

Run from the repository root with the original `SONY` MP4, unmodified `FFMPEG`, `VERILATOR`, and `FFMPEG_8_SOURCE_ARCHIVE` set to local paths. Use a private workspace for source bytes or raw pixels. The archive must match the FFmpeg 8.0 SHA-256 recorded in the receipt.

```sh
SCRATCH=$(mktemp -d)

python3 loadouts/hawkeye/tests/p5-avc-ingress/prepare_native_avc.py \
  "$SONY" "$SCRATCH/sony" --ffmpeg "$FFMPEG"

"$FFMPEG" -hide_banner -nostdin -nostats -loglevel info -xerror -i "$SONY" \
  -map 0:v:0 -c:v copy -bsf:v trace_headers -f null - 2> "$SCRATCH/headers.log"

python3 loadouts/hawkeye/transcoder/avc_uhd/syntax/inter_first/reconstruct/test_sony_inter_reconstruct.py \
  "$SCRATCH/inter" "$SCRATCH/sony" "$SCRATCH/headers.log" \
  --ffmpeg-archive "$FFMPEG_8_SOURCE_ARCHIVE" --ffmpeg "$FFMPEG" --verilator "$VERILATOR"
```

Use `--oracle-work` with a previous probe directory to reuse the pinned FFmpeg instrumentation. Use `--reference` to supply the original RTL I420 surface directly. The default stock regeneration must match that surface byte for byte.
