# Measured AV1 quality at 800 kb/s

[Recommendation](results/decision.md) · [Offline report](results/report.html) · [Executed notebook](results/CertusPro-800.executed.ipynb) · [Results only](FPV800-hardware-results.zip)

This round implements the [quality experiments](../duel/VMAF_NEXT.md) on the existing Transcodium port for the LFCPNX-100. The test input is 854 × 480 I420 at 30 frames per second. The host prepares that resolution before DMA. FPGA logic never downsizes the picture and never fetches a reference from the host. The [earlier size experiments](../E/README.md) cover the other resolutions with different hardware configurations.

## Physical implementations

| Store | Image | Source manifest | Change from its prior image |
|---|---|---|---|
| Internal EBR and LRAM | [F mix9](../F/build/mix9/SHA256SUMS) | [F map](../F/build/map_mix/inputs.sha256) | [F module digests](cad/F/mix/candidate.json) |
| FPGA-attached LPDDR4 | [H mix3](../H/build/mix3/SHA256SUMS) | [H map](../H/build/map_mix/inputs.sha256) | [H module digests](cad/H/mix/candidate.json) |

Each invocation uses one volatile SRAM load, verifies PCIe operation, captures the measurements, and restores the original r7s8 image and LPC7 driver. The [session inventory](results/receipts.csv) identifies the image and both programming receipts. No flash was programmed. The [timing records](results/routes.csv) distinguish signed-off images, failed alternatives and placements stopped after signoff. The alternate BAR and entropy predecoders are absent from both finalists.

## Encoder changes

- [Sol](sol/README.md) scored each of nine motion choices using SAD and estimated AV1 signaling cost, with higher penalties as the stripe budget fills. The selector mirrors the spatial predictor in the syntax writer. [Sol's simulation tables](sol/results/contrasts.csv) separate the motion and allocation changes.
- [Astra](astra/README.md) adjusted the allocation of bytes across the image, the suppression of small luma DC terms and coefficient retention near coherent edges. The physical main run used gain 1, cost 5 and allocation 15. The comparison used gain 5 on the earlier FPGA images. The same native luma filter and key policy apply to both.
- [Terra](terra/README.md) checked older references, search positions and directional filtering. The [fine motion implementation](terra/TWO.md) failed routed hot setup. The [repeatability trial](terra/repeat/README.md) varies input and memory timing in a testbench to explain a difference observed between physical runs.

The camera is a separate capture in each trial. The software delivers native frames, generates AV1 headers and limits the AV1 release rate. The FPGA performs motion search, prediction, residual coding and reconstruction. Keys appear at startup, on a detected cut and after at most 90 pictures. Both designs predict only from the last reconstructed picture. H alternates write and read slots and verifies writes. F protects the previous pixels until the search no longer needs them.

## Retained measurements

| Session prefix | Purpose | Input |
|---|---|---|
| pressureF, retryF, pressureH | Test four existing threshold settings | 270 frames per flight and 90 per other clip |
| baseF, baseH | Check 30-picture rate versus elapsed-second rate | 16 complete files per build |
| guardF, guardH | Limit admission of complete packets | 16 complete files per build |
| finalH, splitH | Revised H, whole packets then early fragments | 16 complete files twice, one live trial |
| equalF, equalH | Primary baseline with fragment release and pinned capture | 16 complete files per build |
| pilotF, pilotH | Primary revised builds under the same release policy and affinity | 16 complete files and one live trial per build |
| balanceF, balanceH | Compare allocations 9 and 15 | Same prefixes as the pressure screen |

Each complete file run contains 14,850 pictures across 16 clips. Quality gives each clip equal weight. For reserved comparisons we use all indices from 540 onward. These sections were separated from the short tuning samples, although the sources have been used in earlier work. The full columns cover the entire playback. In the CSV tables, quality and vision counts follow the named scope. Rate, hardware, latency and key counts cover complete recordings. Use `late_scored` for the subset and `late` for the complete recording. The first pressure attempt on clip 08 encountered a PCIe link interruption. The [exclusion record](logs/excluded.json) names the replacement.

## Rebuild the report locally

From the fpv800 directory, run the following with the existing local camera environment, Jupyter kernel, diagram assets and CAD reports available.

    bash next/bench/rebuild.sh

This validates the records, rebuilds tables, renders diagrams and radar plots, executes the numerical notebook and checks the archive. It has no board or camera access. The output archive contains the executed report and compact tables and figures. Running the notebook again requires this checkout. Verification of decoded pixels from scratch requires new capture because the temporary raw and encoded media were removed.

The [capture configurations](link/) lock the image digests, host code and input manifest. The [measurement code](link/measure.py) verifies source and submitted hashes, tile padding, the decoded AV1 reference with dav1d and libaom, rate and camera telemetry before retiring the temporary data. The [two timing replays](bench/compare.py) reuse one set of packet sizes and host timestamps to compare rate-limiter behavior. They cannot measure radio, display or end-to-end piloting latency.
