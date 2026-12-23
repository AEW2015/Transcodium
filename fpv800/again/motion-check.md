# Where to test more motion choices

Source-only diagnostic for the 854 × 480, 30 Hz F and H hardware runs. These figures measure how closely a block can be predicted from the previous filtered source frame. They do not measure AV1 output quality or bitrate. No FPGA write or new video file was needed.

## Measurements

For each new set of offsets, the percentage is the reduction in the sum of absolute luma errors compared with the existing nine positions. Positive is better. Each row retains the original candidates. The first two columns cover the same 784 × 416 interior crop on every picture. The last column covers only the 171 inter pictures on Freestyle Peak where the previous on-chip run scored below 10 VMAF at 50 ms.

| Extra offsets, pixels | Bando, 799 pictures | Freestyle Peak, 356 pictures | Freestyle Peak below 10 |
|---|---:|---:|---:|
| ±32 horizontal | 3.89% | 2.45% | 2.46% |
| ±32 vertical | 2.53% | 1.96% | 1.75% |
| ±32 on both axes | 5.92% | 4.00% | 3.84% |
| ±4 horizontal | 3.98% | 1.56% | 1.40% |
| ±4 vertical | 4.32% | 1.00% | 0.99% |
| ±4 on both axes | 7.39% | 2.32% | 2.16% |
| ±4 and ±8 on both axes | 11.16% | 3.63% | 3.35% |
| ±4, ±8 and ±32 on both axes | 15.65% | 6.99% | 6.59% |

## Method

- Stream 1080p30 I420 sources 01 and 02 through the existing Lanczos conversion and native edge conditioner with the same settings as the final runs. SHA-256 of the full filtered input matched [both hardware sessions](results/final_sessions.csv) for each clip.
- Starting at zero-based frame 540, include every inter picture and exclude the key positions in each on-chip audit. Compare to the immediately preceding conditioned frame, including a preceding key when applicable.
- Use 16 × 16 luma blocks wholly contained in x = 32–815 and y = 32–447. For each block compute the minimum sum of absolute differences across the Cartesian product of {−16, 0, +16} on the horizontal and vertical axes. Repeat with each group of extra offsets. Each extra offset moves on only one axis. Reduce over blocks and frames before dividing.
- Baseline mean absolute errors were 14.24 and 21.22 luma levels per pixel respectively. With ±32 horizontal added they were 13.68 and 20.70. An independent check on a larger crop found that **replacing** the four 16-pixel diagonals with four 8-pixel axial offsets made Freestyle Peak prediction error 2.10% worse.

## Implementation implications

Two extra horizontal positions at ±32 pixels can address complete 16-pixel blocks in the existing cached row. This avoids adding rows to the reference window. The search controller, legality masks, motion pricing and AV1 vector writer would need to support the new choices and signed differences up to 64 pixels. Verify emitted syntax and decoder reconstruction with both memory paths. The extra two candidates require 32 more column comparisons per searched block if evaluated serially.

This diagnostic omits reconstruction drift, vector signaling, block rate pressure, chroma and extra hardware cycles. Evaluate the candidates in closed-loop simulation before committing to routing. The source sections have now informed motion design and should be complemented by new footage in the next evaluation.
