# CertusPro-NX flight video with 2% link headroom

[IEEE conference format](results/Transcodium-FPV800-IEEE.pdf) · [FPGA utilization diagram](results/utilization-print.pdf) · [Presentation version](results/utilization.png) · [Editable SVG](results/utilization.svg) · [Hierarchy manifest](results/utilization.json)

The diagram uses one area scale for mapped LUT4s across both designs. The bars show the share of the available LUT4s, registers, EBRs and LRAMs used by each complete design. The control and input branches share one rectangle.

[White paper](results/Transcodium-FPV800.pdf) · [Functional diagram](results/functional.pdf) · [Motion vectors and memory](results/functional-memory.pdf) · [Interactive scaling model](results/scaling.html)

[Decision](results/decision.md) · [Read the report](results/report.html) · [Executed notebook](results/CertusPro-800.executed.ipynb) · [Interactive radar charts](results/radar.html) · [Encoder diagrams](results/architecture.pdf)

Two separate Transcodium AV1 bitstreams run sequentially on the same LFCPNX-100. F uses internal EBR and LRAM for the reconstructed reference. H stores it in FPGA-attached LPDDR4. Each takes native 854 × 480 I420 at 30 Hz from the host. Neither scales the picture inside the FPGA. The rate test includes the assembled AV1 headers. The 784 kb/s limit reserves 16 kb/s out of a hypothetical 800 kb/s link for other traffic.

## Reading the measurements

- [Trial protocol](protocol.md) and [sender selection](results/selection.md) distinguish the planned comparison from the later flight diagnostics.
- [Comparison](results/comparison.csv) includes the earlier 800 kb/s results, the same old images rerun at 784 kb/s, and the new allocation and sender at 784 kb/s. Compare fixed and regional display on the same packets.
- [Quality and delay](results/final_summary.csv), [receiver paths](results/final_receiver.csv), [tracking costs](results/final_tracking.csv) and [all recordings](results/final_scenes.csv) give the main results. In raw summaries, quality and tasks use the indicated segment. Rate and timing use contiguous complete recordings. The receiver tables scope both timing and quality to the stated segment.
- [Keyframes](results/cadence.csv), [link sensitivity](results/capacity.csv), [late bursts](results/bursts.csv) and [supplementary flights](results/flight_comparison.csv) describe recovery opportunities, throughput margin and failure cases. No radio loss, RF link or glass-to-glass delay was measured.
- [Hardware](results/final_hardware.csv), [timing results](results/routes.csv), [volatile programming receipts](results/receipts.csv) and [peak build memory](logs/build-complete.txt) document the physical runs. The report distinguishes earlier camera results from the current [device check](logs/camera.txt).
- [On-chip simulations](sol/README.md), [LPDDR4 simulations](terra/README.md) and [receiver experiments](astra/README.md) document the selection work.

## Replay

The results ZIP contains only numerical evidence, programming receipts, diagrams and reports. Extract it and open `results/report.html` for the static report or `results/radar.html` to compare clips. Run `sha256sum --check --quiet SHA256SUMS` from the extracted directory to verify integrity. The notebook also runs in that directory structure using Python with IPython. Its recorded kernel name is `scu200-camera`. A local Python kernel can be selected when opening the notebook elsewhere.

In the full Transcodium workspace, run `bash pilot/bench/rebuild.sh` from `fpv800` to regenerate the tables, receipt checks, figures, paper, executed notebook and archive. It uses the existing bench Python environment, system PyCairo, the local diagram utilities and pdfLaTeX with Latin Modern, IEEEtran and the recommended fonts. It never programs the board. The worktree retains implementation and test sources. The results ZIP omits hardware binaries, libraries, proprietary IP, video streams and raw pictures. Re-encoding or rescoring pixels requires the original recordings and a fresh bench session.
