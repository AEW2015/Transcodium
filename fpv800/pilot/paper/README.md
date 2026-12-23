# AV1 for first-person flight at 800 kb/s

Open [Transcodium-FPV800.pdf](Transcodium-FPV800.pdf) or run `bash build.sh` in this directory. The build uses pdfLaTeX with Latin Modern, the standard recommended LaTeX packages and the included typeset rows and vector figures. No video, FPGA hardware, network access or Python is needed to typeset the PDF. Run `sha256sum --check --quiet SHA256SUMS` immediately after extracting the source ZIP to check the supplied files.

The two functional diagrams are [the complete path](figures/functional.pdf) and [motion and reference storage](figures/functional-memory.pdf). The scaling calculations have an [offline guide](scaling/model.md). Run `python3 -B scaling/model.py --offline` to recalculate the sizes, bandwidth and link scenarios from the included numerical measurements. The [interactive planner](scaling.html) and its figures work offline.

Rebuilding the underlying statistics and drawings requires the Transcodium workspace and its design and benchmark receipts. From the workspace's `fpv800` directory run `bash pilot/bench/rebuild.sh`. The Python generators accompany this source so their assumptions and table construction can be inspected. A separate results archive contains the notebook and hardware records. No images of the source video or compressed streams are distributed.
