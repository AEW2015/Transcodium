# Motion search and receiver tuning at 800 kb/s

[Piloting decision](results/decision.md) · [Hardware report](results/report.html) · [Executed notebook](results/CertusPro-800.executed.ipynb) · [Interactive radar charts](results/radar.html) · [FPGA diagrams](results/architecture.pdf) · [Motion comparison](results/motion.png)

## What ran

One CertusPro-NX LFCPNX-100 was programmed in volatile SRAM for each test. The two independent encoders have separate RTL, memory paths, timing audits and images. The on-chip design uses EBR and LRAM for reference storage. The external design accesses board LPDDR4 through an AXI interface. It checks writes with a separate readback. Neither encoder uses host memory for its reference picture.

| Search positions | On-chip F | LPDDR4 H | Motion choices |
| --- | --- | --- | --- |
| 9 | hostF, view1 | hostH, readyp7 | Zero and eight surrounding positions at 16-pixel spacing |
| 11 | wideF, stretch1 | wideH, stretch7 | Add ±32 horizontally |
| 15 | fineF, finer7 | fineH, finer7 | Also add ±4 and ±8 horizontally with chroma in strips |

The selected workspace images are `F/build/stretch1/routed.bit` and `H/build/stretch7/routed.bit` relative to `fpv800/`. For the 15-position alternatives use the separate `F/build/finer7/` and `H/build/finer7/` directories. The matching bench driver and host configuration are identified in each experiment receipt. The results bundle excludes hardware binaries.

All entries take native 854 × 480 I420 prepared by the host at 30 pictures per second. The host filters luma, selects frame type and allocation policy, frames the AV1 packets and paces their release. The FPGA performs motion search, prediction, transform, quantization, entropy coding and reference reconstruction. The AV1 stream starts with a keyframe and uses another on a detected cut or after 90 pictures. Every other picture uses inter-frame coding with one reconstructed LAST reference. The FPGA never scales input.

The comparison uses all 16 continuous recordings. Each data point in the flight comparison averages Bando and Freestyle Peak with equal weight. The reserved comparison starts at frame 540 of each file. It excludes the short tuning samples but uses footage seen during earlier analysis. The full suite gives each clip equal weight for quality and pools every packet for bitrate and delivery timing. The camera was disconnected. Historical live measurements in the notebook come from different images.

## Reading the evidence

- [Motion and receiver comparison](results/comparison.csv) separates the reconstruction from the previous and new display filters applied to identical bytes. Each path includes its own measured CPU processing time. The separate tracking filter supplies feature tracking only. The other tasks use the display branch. Inference time is excluded.
- [Receiver by clip](results/final_receiver_clips.csv) and [unfiltered results by clip](results/final_scenes.csv) include VMAF, VMAF NEG, SSIM and task counts. Object and word recall measure preservation of detections on the original frames. The samples lack independent manual ground truth.
- [Latency sensitivity](results/delay.csv) and [payload capacity](results/capacity.csv) show what happens with extra delay or less payload bandwidth. The clock begins at scheduled input. Measured sender timing includes host work, PCIe, FPGA processing and packet admission. Delivery uses an ideal 800,000 bit/s AV1 FIFO. Exposure, radio protocol, loss, decoding and display scanout remain unmeasured.
- [Routes](results/routes.csv), [hardware resources](results/final_hardware.csv), [matched sources](results/final_matched.csv) and [programming receipts](results/receipts.csv) trace the comparison back to the bench. Every programmed image passed DRC and grade 9 timing on the original clocks. Each capture restored the resident image and driver. No flash was written.
- [Repeat test](results/repeat.csv) records a second replay of all 900 Mountain Drive pictures on the 11-position on-chip image. The first run experienced a late host start. Both trials are retained and only the first contributes to the rankings.
- [Build memory](logs/build-complete.txt) covers synthesis and routing with overlapping sessions. The shared collector sampled every five seconds, with a longest gap of 5.1 seconds. Host memory use peaked at 23.52 GiB with 3.14 GiB available at the low point and zero out-of-memory kills. One stalled synthesis was restarted from identical inputs. Four of seven new routes passed timing.
- [Protocol](protocol.md), [motion experiments](sol/README.md), [transport experiments](astra/README.md), [receiver training](terra/README.md) and [CDEF model](terra/CDEF.md) explain which alternatives were simulated. The shorter DMA formats and in-loop CDEF model were excluded from the physical comparison.

## Reproduction

Open `results/report.html` offline or read the executed notebook. To rerun the notebook from the extracted evidence bundle, verify `sha256sum -c SHA256SUMS` in the extraction directory, then open the notebook from `results/` with a Python 3 Jupyter kernel. The notebook uses packaged numerical traces, signoff reports and image digests in this mode.

In the original workspace, run `bash improve/bench/rebuild.sh` from `fpv800/` to repeat the offline checks, validate the actual routed bitstreams and timing reports, regenerate figures and execute the notebook. This command never programs the board. The workspace also contains the staged RTL under `improve/cad/`, host code in `improve/bench/` and checkers for both reference layouts. Hardware output and decoded pictures were temporary. Recomputing the visual metrics from scratch requires fresh hardware captures with the same native source hashes.
