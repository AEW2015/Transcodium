# Terra external-memory contender

The target is the **H route63 CertusPro-NX image with LPDDR4**, supplied with native 854 × 480 I420 at 30 frames/s. Neither the existing FPGA image nor its 83⅓ MHz codec and AXI clocks change. The contender changes the native source preparation and the existing motion-search threshold. The archived H9/90 setup is the control. Both use the original source for cut detection, a startup key, a 90-picture ceiling and the same 800,000 bit/s AV1 ceiling including OBU framing. No postprocessing is used in scoring.

## Method

The encoder mainly preserves low-order 16×16 transform coefficients under rate pressure. The host estimates spatial activity on a sparse luma grid and recent motion from absolute differences between successive sparse samples. The moving average weights the previous estimate by 5/8. The first picture starts at 10 luma levels. No scene IDs, future pictures or decoder pixels enter the decision.

* Spatial activity is the mean capped absolute difference between a sample and its four neighbors at four pixels' distance. The cap is 16 luma levels.
* Set strength to the integer part of 2 + 0.6 × spatial activity + 0.24 × motion, clipped to [2, 10]. Estimate a band of local detail as the difference of rounded 3×3 and 13×13 means. This excludes much of the finest input noise. Add strength/16 of the difference to luma, limited to ±2 × strength and saturated to the 8-bit range. Reflect the source at boundaries. The two chroma planes are copied exactly. Converted AV1 chroma may still change because of motion and shared bit allocation.
* Choose H motion code 5 when smoothed motion exceeds 11 luma levels and 9 otherwise. The cheaper motion choice then requires an improvement of 4 or 8 SAD units per visible sample, respectively. The codec compares the same nine aligned positions and retains the decoded LAST in external memory.
* `Policy.apply` returns a borrowed view valid until the next synchronous call. One policy instance owns one native output frame and a 60 × 107 signed sample grid. It never receives a reference picture over PCIe.

The frozen dependencies are [policy.py](policy.py), [condition.cpp](condition.cpp), the corresponding `condition.so`, and the existing NumPy installation. [check.json](check.json) contains their hashes, a byte-for-byte independent NumPy check and a hot-path microbenchmark. The AVX2 host adapter uses preallocated output and a small row of integer sums. There is no compilation on the hot path.

## Reproduction

Run in `fpv800/duel/terra` with the camera notebook Python and its sibling FFmpeg. The generated Verilator files and simulation outputs are private to this directory. The existing H and E artifacts remain read-only.

```sh
export PY="$HOME/amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/python"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
bash build.sh
"$PY" -B check.py > check.json
bash fast/build.sh
"$PY" -B compare.py base adapt blend1 blend3 edge3 plain3 --start 0 -n 20 -j 4
"$PY" -B detail.py runs/axi-*-00-20
"$PY" -B compare.py --full-requester base --start 0 -n 60 --scene 01 02 -j 1
bash sweep.sh
"$PY" -B detail.py runs/dma-*-00-60
"$PY" -B report.py
```

Build steps are for a fresh copy with an empty runs directory and the matching local toolchain. The two shared-object entry points allow an ablation with an unsmoothed detail input and the final 3×3 detail input. Files already locked for a physical run should stay unchanged. The report checks the hot-path hashes. Existing result directories are cached, so use a fresh copy for changes.

## Interpreting the evidence

**Screening.** `tune.py` drives the archived matched H requester. The faster `fast/` bench drives the same H ingress, strip store, motion, codec, feedback and AXI RTL directly. It feeds the input ring on a modeled three-of-four cycle schedule with queued data and omits PCIe. Its [stage script](fast/stage.py) checks every design source against H map6 and reuses the matched AXI scoreboard. Tests include randomized backpressure, delayed replies, independent channel stalls, a synthetic refresh gap and delayed first write address. Each trial checks the envelope and LAST field and compares every simulated replacement byte against the padded reconstruction from both dav1d and libaom. The fast and full testbenches can legitimately produce different entropy bytes when stalls change the feedback timing.

[band-detail.log](band-detail.log) reports VMAF, VMAF NEG, float SSIM, Y RMSE, combined UV RMSE and the percentage of extreme luma codes in that order. The two 20-picture tuning excerpts use the original unmodified 1080p sources for scoring. The fast AXI baseline scored 9.83 and 6.43 VMAF, 9.79 and 5.65 NEG, 0.6650 and 0.8899 SSIM. The selected `blend3` candidate scored 14.06 and 7.54 VMAF, 13.50 and 5.88 NEG, 0.6658 and 0.8853 SSIM. This tradeoff includes higher sample error on both clips. It motivated the bounded detail correction and unchanged chroma. These tuning samples do not establish performance on unseen material.

**Complete requester.** [report.py](report.py) analyzes the first 60 pictures of each flight clip and the first 30 of the other clips. It uses a fresh full requester control for flights with causal cut detection. For 03–16 it checks the matched archived H9 streams against that same schedule, native samples and requester binary. The report recomputes preconditioning and frame IDs, verifies OBU boundaries and counts every packet byte. [frames.csv](frames.csv) has movement gain, deadline, quality, AXI counts and stalls by frame. [scenes.csv](scenes.csv) and [summary.json](summary.json) aggregate, with explicit missing entries when invoked with `--partial`. No tuning window extends beyond source picture 89. The measured board comparisons belong to the separate common physical runner.

The report models packet-ready time as requester cycles at 250 MHz plus 1.9 ms of host service for both policies. Arrival adds serialized delivery at 100 bytes/ms, including any backlog. The 50 ms check includes no radio overhead, camera capture, display or decoder delay. The per-run diagnostic timing recorded by `tune.py` instead uses a 1.4 ms allowance plus observed key selection, filter and tiler time. When diagnostic and model schedules differ, the declared common model is scored separately and the diagnostic trace is retained. Rate acceptance requires ≤3,333 bytes per packet and ≤100,000 bytes for every contiguous 30-picture window. Those are observed acceptance checks. This software does not truncate AV1 packets or prove an upper bound for every possible input.

**Traffic.** Each padded picture is 896 × 512 pixels and has 1,792 records of 272 bytes. The controller accepts 15,232 32-byte writes and 15,232 verification reads per picture. Each inter additionally reads 15,232 beats for the previous reconstruction, or 1,462,272 AXI bytes total. No reference payload is in the PCIe transactions. There are 238 replacement bursts and 238 verification bursts per picture, plus 1,008 prior bursts per inter picture. AXI read/write wait counts measure cycles without progress during an active transaction. Wait intervals can overlap one another and codec work. The model exercises the AXI-facing client and does not simulate DRAM electrical behavior, physical pin timing or the LPDDR4 PHY.


The log [flight-detail.log](flight-detail.log) uses the full requester for 60 pictures from each flight. The [summary](summary.json) contains the paired results and the list of any missing mixed-prefix simulations. One spare worker was assigned the same final policy for scene 16 in a separate directory, marked `extra-final`. All full-requester runs use the same archived matched simulator. Simulations were time-bounded ahead of hardware capture.


## Flight prefix results

These are paired 60-frame **training** runs per flight, 120 pictures per policy, using the full matched requester and the common service-time model. Final policy selection preceded these runs. Some of the same source samples informed parameter selection. The independent hardware holdout is the appropriate basis for deployment comparisons.

| Metric | H9/90 | Terra |
|---|---:|---:|
| 50 ms VMAF | 11.661 | 15.245 |
| VMAF NEG | 10.783 | 13.063 |
| 50 ms SSIM | 0.79805 | 0.79652 |
| Mean frame luma RMSE | 11.542 | 12.009 |
| Mean frame chroma RMSE | 2.673 | 2.732 |
| Mean bit/s including headers | 698,422 | 718,378 |
| Peak rolling second, bytes | 95,874 | 96,280 |
| Peak packet, bytes | 3,216 | 3,235 |
| 50 ms misses | 0 | 0 |
| Arrival p95, ms | 47.18 | 47.34 |
| AXI payload MB/s | 43.503 | 43.503 |

All 62 consecutive one-second windows per policy passed. The stronger contour rendition trades some sample fidelity for detail. The gain is smaller under the enhancement-sensitive NEG evaluation. SSIM rose on the first flight and fell on the second. All AXI read and verification checks passed in the paired simulation. These results do not measure physical capture or establish suitability for solo flight.


## Retained evidence

The complete first-30-picture comparison covers all 16 clips. At a common modeled 50 ms deadline the control and Terra scored 10.2566 and 14.3984 VMAF, 0.75146 and 0.74859 SSIM, and 703,740 and 711,982 bit/s respectively. Across all 540 pictures per policy, including the extra 30 pictures of both flight clips, all 76 rolling windows passed. Terra peaked at 96,693 bytes in one second and 3,260 bytes per packet.

Scene 15 was replayed separately after the hardware session. The diagnostic schedule observed four late frames during host contention and scored 8.284 VMAF and 0.63382 SSIM. The same AV1 stream rescored with the common 1.9 ms host allowance had zero modeled late frames and scored 8.698 VMAF and 0.66668 SSIM. Both outcomes remain in [the diagnostic receipt](runs/dma-final-480-15-00-30/results.json) and [the common-model trace](runs/dma-final-480-15-00-30/common-service.json).

Only compact results are retained. The 71 generated video streams were removed after checking their digests. The candidate and the two new flight controls were decoded, hashed and checked during this replay. For the other 14 control prefixes the final aggregation used archived decoder receipts and verified frame logs after the historical streams were removed. The `obu_rechecked` field records which streams were directly available during aggregation. Running `python3 -B retained.py` checks the saved metrics and hashes without videos. Repeating the decoder checks needs fresh generation using the commands above.
