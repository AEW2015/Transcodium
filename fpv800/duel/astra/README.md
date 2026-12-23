# Astra’s shared advice for Sol and Terra

The two hardware designs use the same coefficient selection in [F](../../F/build/map/inputs/last_worker.sv#L680) and [H](../../H/build/map6/inputs/last_worker.sv#L680). Each 16 × 16 transform retains a triangular band through diagonal 7, plus diagonal 8 at low rate pressure. The low horizontal and vertical coefficients receive preferential treatment under pressure. Some apparent sharpening can increase the VMAF score without preserving more detail. I recommended trialing mild to strong local luma contrast, checking VMAF NEG and SSIM, leaving chroma intact and watching the motion threshold.

Both [F](../../F/build/map/inputs/ingress_pair.sv#L86) and [H](../../H/build/map6/inputs/ingress_pair.sv#L133) interpret motion codes 5 and 9 as minimum mean SAD improvements of 4 and 8 luma levels. This is separate from filter strength. At a peak picture size of 3,230 bytes, serialization at 800 kb/s takes 32.30 ms. The remaining 17.70 ms for a 50 ms deadline assumes an empty link with no transport overhead. The host filter belongs inside the timing measurement.

## Shared activity signal

For a sparse grid starting at (4, 4) with spacing 8, use each center and its four axial neighbors at distance 4. Require all five positions to be in bounds. This gives 6,254 sampled centers per native 854 × 480 picture. Define

```
mean_neighbor = (north + south + east + west + 2) >> 2
A = mean(min(16, abs(center − mean_neighbor)))
```

The signal uses only the current input. It requires no previous picture, scene label or lookahead. Each agent can adapt its own contrast strength and cap using A. The camera or video host already holds the full native input before FPGA submission. A single-pass streaming implementation with no frame buffer would need a different timing arrangement or a lagged scalar.

## Prefix evidence

[activity.py](activity.py) samples every third frame of the first 90 pictures of each of the two flight clips. Median A is 6.19 on Bando and 2.55 on Freestyle Peak. [prefix.py](prefix.py) matches those same 60 sampled frames to existing F Verilator results from the fixed-filter sweep. It uses full-prefix filter runs, so inter dependencies can span activity changes. Deltas in the table compare stronger and milder 7 × 7 corrections at fixed motion code 5. The stronger correction applies 16/16 local contrast capped at ±32. The milder one applies 12/16 capped at ±24.

| Flight sample | Frames | Δ VMAF | Δ VMAF NEG | Δ SSIM |
|---|---:|---:|---:|---:|
| Bando, A ≥ 5 | 18 | +1.25 | +0.76 | −0.0028 |
| Bando, A < 2 | 7 | +2.31 | −0.67 | −0.0005 |
| Freestyle Peak, 2 ≤ A < 5 | 30 | +0.45 | −0.70 | −0.0060 |

The [complete table](training.csv) includes Bando's five middle-activity samples and differences from the untreated control. These descriptive results support an adaptive trial and independent measurement on held-out footage. They concern encoded training pictures before any display deadline. The physical comparisons determine the winner.

To reproduce, use the repository benchmark Python environment with NumPy and run `python -B duel/astra/activity.py` and `python -B duel/astra/prefix.py` from `fpv800/` after generating Sol’s fixed 90-picture training results.
