# Sol on-chip contender

The contender accepts native 854 × 480 planar 8-bit I420 at 30 pictures/s. It uses the existing F image, with all LAST prediction, reconstructed storage, motion selection and AV1 coefficient coding inside the FPGA. The host operates on one native frame at a time. It never sends a reference through PCIe. No extra scaling stage, temporal lookahead, source labels or scene identifiers enter the policy.

## Runtime

Use `Policy(854,480)` from [policy.py](policy.py) once per session. After selecting the key on the original input, pass that same input to `apply(raw)`. Feed the returned contiguous bytes to the existing F tiler. Encode the returned gain in frame ID bits 55 through 48. The output view is valid until the next call. One instance serves one thread. The policy requires NumPy, ctypes and [detail.so](detail.so), built from [detail.cpp](detail.cpp) with AVX2 for this x86-64 host. The shared object links only libc. The runtime does not invoke a compiler. Its normal operating limit is one output picture buffer and a small row of running sums. The host's F key and feedback policy remains unchanged, including the 90-picture backstop and a key on a detected scene cut.

The 16×16 transforms retain a limited set of low-frequency coefficients. A small, bounded increase in contrast helps some edges pass the retained-level thresholds. A larger correction can produce halos and reduce SSIM. The tested rule uses these steps.

1. At 6,254 centers on the current luma plane, compare the center with the rounded average of the four neighbors at distance four. Take the average absolute difference A after limiting each term to 16.
2. Set strength to the nearest integer to 4 + 2A, clamped to 12 through 16. For each luma sample, compute the difference from a rounded 7×7 box mean with reflected borders. Multiply the difference by strength/16 and round, with ties toward positive infinity.
3. Limit the correction to twice the strength in either direction, add it to the original sample and clip to the legal 16–235 range. Pass the original U and V planes through byte for byte.
4. Use motion gain code 5, requiring a SAD reduction of four per visible luma sample in the existing nine-position selector. The pressure bit remains clear.

The [microbenchmark](profile.json) measures 540 applications on the 90-picture training prefix, with six passes. [profile_filter.py](profile_filter.py) checks the compiled result against an independent NumPy and OpenCV implementation, including reflected borders, extreme values and byte-exact chroma. Timings are workstation observations.

## Evaluation

Only pictures 0 through 89 of the 16 complete native files are used for the training comparison. The first 90 pictures are disjoint from the old 405–494 slices. The primary flight subset is clips 01 and 02. All source frame indexes are identical between the two trial arms. All displayed metrics use the original, untreated 1920 × 1080 source. The source and destination are aligned at 30 fps and the visible AV1 image is expanded by the usual bicubic display transform.

- [trial.py](trial.py) feeds the mapped F modules through the source ring at 96 native DWORDs plus 64 spacing cycles per block when ready. The simulator includes the real internal LAST RAM and motion cache. It omits PCIe and the trailing transport padding. Quantization, tile rate control, reconstruction and entropy generation all run in RTL. The wrapper hashes every replacement using F's rolling 128-bit check. Both dav1d and libaom must regenerate the checks from uncropped decoded frames. AV1 byte counts include all sequence, temporal and frame headers.
- [requester.py](requester.py) separately runs the complete pre-existing LPC7 requester model for five pictures from each flight clip. Both decoders compare all reconstructed records with the full write traces. Timing of input availability affects the byte-feedback controller, so direct and requester runs can produce different packets.
- [assess.py](assess.py) combines recorded F9/90 service times for the same training frames with the observed added filter time, then models a serialized 800 kb/s link. The latest picture available by 50 ms is shown. Late arrivals, held pictures and initial blanks are counted explicitly. These are delivery estimates. The simulator cycle counts alone exclude board and transfer costs. There is no camera, RF, receiver decode or display overhead in the model.
- VMAF v0.6.1, its no-enhancement-gain variant, float SSIM and mean absolute chroma error are evaluated on the same displayed timeline. The midpoint task window spans frames 45 through 55. Feature tracks use all 11 pictures, with object and OCR assessment at the first picture. Their reference is the task output on the clean source.
- Every 30-picture sliding window within a clip must stay within 100,000 bytes and every picture must stay within 3,333 bytes. These checks describe tested streams. A feedback controller alone cannot guarantee a bound for arbitrary future inputs. A strict egress gate would withhold an oversized packet and force an independent key on the next input.

The broad exploratory sweep used [explore.py](explore.py) and direct RTL on 12, 14, 18, 32, 42 and 90 picture prefixes. Extreme controls included a chroma suppression ablation, which is unsuitable for deployment. All final variants preserved source chroma. Large-radius sharpening increased ordinary VMAF but reduced VMAF NEG on the smoother flight clip. The bounded 7×7 rule was selected to balance both VMAF versions, SSIM, chroma and task retention. [balance-summary.csv](balance-summary.csv) and [first-summary.csv](first-summary.csv) contain fixed-strength comparisons. See [summary.csv](summary.csv), [scenes.csv](scenes.csv) and [frames.csv](frames.csv) for final numbers and [receipt.json](receipt.json) for provenance.

## Reproduction

Run `bash reproduce.sh` in this directory to verify the completed archive. In a fresh copy with no saved runs, run `bash detail.sh` and `bash build.sh` first. Both use the existing local offline CPU tool image. Then `bash reproduce.sh` builds both 90-frame simulations and assessments. The script requires the original F control traces, native files, video sources, models and Python environment. The legacy control is also checked by verifying that the conditioned-input hash is identical to the clean native-input hash and that every motion code is 9. The archived tuning runs span revisions of the filter. Their exploratory implementation hash is informational. The final arm explicitly verifies the frozen runtime policy and the rebuilt source list against the mapped F files.

## Training results

Each arm includes 1,440 packets from 16 clips and 976 complete, overlapping one-second windows. All passed both bounds. The direct RTL trial and service-time model give the following results.

| Scope | Mode | 50 ms VMAF | 50 ms NEG | 50 ms SSIM | Mean UV error | Mean kb/s |
|---|---|---:|---:|---:|---:|---:|
| Flight | F9/90 | 18.358 | 17.185 | 0.81884 | 1.715 | 696.18 |
| Flight | Sol | 22.626 | 19.668 | 0.80982 | 1.792 | 730.76 |
| All 16 | F9/90 | 12.213 | 11.383 | 0.75465 | 2.198 | 702.05 |
| All 16 | Sol | 17.771 | 13.902 | 0.74040 | 2.307 | 717.08 |

Sol reached 3,260 bytes per packet and 96,839 bytes in the busiest 30-frame window. Three modeled arrivals missed 50 ms, compared with two for the control. Both arms repeated one displayed picture. The flight sample retained 23 of 230 source tracks with Sol and 22 with the control. Across all clips Sol retained 155 of 2,431 source tracks, 9 of 71 source detections and 7 of 587 source words. The control retained 166, 15 and 7 respectively. Score gains come with lower structural similarity and mixed task retention. These data support a physical trial and do not establish a piloting advantage.

Both complete LPC7 requester tests passed the exact replacement-byte checks in dav1d and libaom. The direct model's per-frame packet lengths differed by up to six bytes from those requester runs, and none of the ten replacement checks matched between the two schedules. Use the physical held-out trials for deployment decisions.
