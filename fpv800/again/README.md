# Two CertusPro-NX encoders at 800 kb/s

[Decision](results/decision.md) · [Offline report](results/report.html) · [Executed notebook](results/CertusPro-800.executed.ipynb) · [Interactive comparison](results/radar.html) · [Compact results](FPV800-flight-results.zip)

The Transcodium encoders run on one LFCPNX-100 in separate SRAM sessions. Each receives native **854 × 480 I420 at 30 fps**. The FPGA never scales the image. The host prepares each native test frame from the same indexed original, applies the selected luma filter, packs blocks and frames the output OBUs. The FPGA performs prediction, transform coding, AV1 entropy coding and reference reconstruction. References stay on the board.

| Entry | Programmed image | LAST storage | LUT4 | EBR | LRAM | Hot / cold setup ns | Hold ns |
|---|---|---|---:|---:|---:|---:|---:|
| A · F | [view1](../F/build/view1/SHA256SUMS) | On chip | 34,012 | 199 | 5 | +0.038 / +0.092 | +0.015 |
| B · H | [readyp7](../H/build/readyp7/SHA256SUMS) | Two LPDDR4 slots with readback | 46,026 | 148 | 1 | +0.022 / +0.107 | +0.003 |

[Block diagrams](results/architecture.pdf) · [Physical checks](results/final_hardware.csv) · [All placement attempts](results/routes.csv) · [Reroute provenance](results/route_lineage.json) · [Load and restore receipts](results/receipts.csv)

The LPDDR4 version independently registers the abort command for the output-ready logic. The original placement missed timing. A route-only pass used the slower grade 8 as an optimization target, then passed the original grade 9 setup checks and fast hold analysis with the same reported timing constraints. The separate credit-register build was superseded. The short simulation memos describe the point in the investigation when each candidate was created. The final hardware results and receipts above record what was actually programmed.

## Experiments

- [Sol](sol/README.md) tested visible-picture allocation on the 896 × 512 coded canvas. Mode 6 shifts 480 nominal bytes to the center, including 210 from the 172 completely padded blocks and 270 from the visible periphery. The partial right column remains eligible for residuals. The encoder retains all records and reconstructs the full reference.
- [Astra](astra/README.md) shortened the fixed host-to-card input from 3,133,440 to 1,150,976 bytes. A 4,096-byte guard page follows the same 1,792 interleaved records. The checked 524,288-byte return size is unchanged. The short driver was temporary. The [LPDDR4 timing change](astra/ready/README.md) has an independent Verilator replay.
- [Host experiments](results/filter_summary.csv) compare native filters and an undershoot response. The selected edge-dependent 7 × 7 conditioner uses [AVX2](sol/vector/README.md) with byte-for-byte validation. The motion price is 5, gain is 1, Q is 160 and AQ is 15. Nine motion candidates use one reconstructed LAST picture. Startup, a detected cut or a maximum interval of 90 pictures triggers a keyframe.
- [Terra](terra/README.md) tested encoder-side CDEF in simulation. A separate AVX-512 display filter processes each decoded native picture. The [receiver comparison](results/final_receiver.csv) charges measured per-picture processing time to its own serial queue. The transmitted AV1 data and FPGA references are identical between receiver options.

## Evidence and limits

The [protocol](protocol.md) specifies the selection and scoring windows. The [previous hardware](../next/README.md) supplies the baseline. Tuning used early samples. The revised pair ran the full 16-clip suite, with frame 540 through the end reported separately. The 16 reserved sections total 6,210 ticks, including 1,170 across the two flight clips. VMAF v0.6.1, VMAF NEG and SSIM use the original unfiltered 1080p pictures on the presentation clock. Both dav1d and libaom are checked against the full padded hardware reconstruction. Task counts are sampled source matches using optical flow, YOLOX and OCR.

The 50 ms measurement starts at the scheduled input tick. It includes measured preparation, DMA, encoder and admission times plus an ideal serialized 800,000 bit/s AV1 queue. Each deadline displays the most recent available picture. The analysis checks admitted fragments and completed packets in sliding seconds and checks every 30 consecutive encoded pictures. Raw production can burst above the ceiling before admission. Actual RF overhead, capture, decoding and panel scanout need separate testing. The camera was absent from the USB inventory during this round. [Earlier live trials](results/previous_camera.csv) use the previous images.

[Per-clip scores](results/final_scenes.csv) · [On-chip radar](results/radar-F.pdf) · [LPDDR4 radar](results/radar-H.pdf) · [Matched sources](results/matched.csv) · [Added delay](results/delay.csv) · [Timing control](results/transit_summary.csv) · [Motion-price sweep](results/price_summary.csv)

The [link capacity replay](results/capacity.csv) varies the available AV1 payload rate from 800 down to 720 kb/s on the same admission traces. It assumes a serial FIFO starting empty on each recording. The encoded packets and release times remain fixed. This tests sensitivity to reduced throughput. It does not model how a new rate controller would respond.

The [build memory log](logs/build-complete.txt) records a peak host RAM use of 22.58 GiB, 4.08 GiB minimum available, a longest sampling gap of 12.3 seconds and no OOM kills.

## Rebuild the report

Run `bash again/bench/rebuild.sh` from the `fpv800` workspace with the existing local toolchain and notebook kernel. It reads the recorded metrics, checks digests and hardware receipts and rebuilds the charts, notebook and zip. It never loads hardware. The zip is for reading and includes the numerical evidence for the full-length trials. Re-execution uses the complete workspace. Raw benchmark sources, previous user-requested watch files and the original resident board image are preserved. No new trial video is retained.
