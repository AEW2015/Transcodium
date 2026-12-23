# Transcodium · CertusPro-NX AV1 at 800 kb/s

This branch adds two independent 480p30 encoders for first-person flight. The FPGA receives native 854 × 480 pictures. Both paths use eleven motion candidates, automatic scene cuts and a 45-picture keyframe limit.

[IEEE paper](fpv800/pilot/results/Transcodium-FPV800-IEEE.pdf) · [LaTeX](fpv800/pilot/paper/ieee/main.tex) · [Scaled FPGA diagram](fpv800/pilot/results/utilization-print.pdf) · [Executed notebook](fpv800/pilot/results/CertusPro-800.executed.ipynb) · [Results](fpv800/pilot/README.md)

| Design | Reference memory | Source | Tested route |
|---|---|---|---|
| A (F) | On-chip EBR and LRAM | [RTL](fpv800/pilot/cad/F/radio/rtl) | radio7 |
| B (H) | FPGA-attached LPDDR4 | [RTL](fpv800/pilot/cad/H/radio/rtl) | radio3 |

## Reproduce the two 800 kb/s releases

```bash
./build-fpv800.sh
```

[Build instructions and exact prerequisites](fpv800/pilot/reproduce/README.md) · [Vendor IP settings](fpv800/pilot/ip/README.md) · [Host and driver tests](fpv800/pilot/host/README.md)

Use `./build-fpv800.sh preflight` to verify all inputs quickly. The default command performs a fresh build with frozen IP, verifies timing and checks the resulting configuration against the tested bitstreams. Use `./build-fpv800.sh --generate` to start from the two Lattice IP packages and project settings. On the original bench `./build-fpv800.sh restore` retrieves the two hardware-tested files without a CAD run. None of these commands programs the FPGA.

Run `bash fpv800/pilot/paper/ieee/build.sh` with IEEEtran and pdfLaTeX to rebuild the paper. The [benchmark](fpv800/pilot/bench) and [trial protocol](fpv800/pilot/protocol.md) document the hardware runs. A fresh checkout includes the source and published measurements. The full bench replay uses local recordings, raw traces, build databases and matching drivers. Generated Lattice PCIe and PLL wrappers and the LPDDR4 controller for H must be supplied locally. The candidate manifests record the expected inputs.

## Original quad-stream design

The instructions below cover the original four-output baseline in the root of the repository.

[**Read the paper (PDF)**](paper/CertusPro-AV1.pdf) · [LaTeX source](paper/main.tex) · [Block diagram](paper/architecture.pdf) · [Build the FPGA](fpga/README.md) · [Run the simulation](tests/README.md)

A single Lattice CertusPro-NX LFCPNX-100 encodes four AV1 streams from one broadcast 1080p30 I420 input. The Z design shares transform and quantization hardware. Each coding lane has its own coding state, rate control and entropy stream. The 2 Mb/s pilot has a separate completion path over the same PCIe endpoint. The FPGA uses on-chip memory throughout.

| Rate cap | Visible resolution | Role |
|---:|---:|---|
| 8 Mb/s | 1920 × 1080 | Full resolution |
| 6 Mb/s | 1920 × 1080 | Full resolution |
| 4 Mb/s | 1280 × 720 | Two-thirds scaler |
| 2 Mb/s | 960 × 540 | Half-scale pilot |

## Run a synthetic frame

From the checkout root on Linux with Python 3.10+, Verilator 5, a C++ compiler, make and FFmpeg with AV1 decoding, run the following command.

    ./test.sh

This builds the requester and all four encoders, generates a tiled test picture, runs RTL simulation, assembles four AV1 packets, decodes them and checks split transport reassembly. The test uses no recorded footage or connected device. Set FFMPEG to select an alternative executable. See [simulation options](tests/README.md) for the optional local Verilator container.

## Build for the board

The hardware target is the CertusPro-NX PCIe Bridge Rev A. Provide the licensed PCIe and PLL wrappers described in [the FPGA instructions](fpga/README.md). With Radiant configured, run the following commands.

    ./fpga/build.sh preflight --ip-dir ip
    ./fpga/build.sh map --ip-dir ip --out build/map
    ./fpga/route.sh build/map build/route --seed 5

The route script runs place and route, three-corner timing and design rule checks before bit generation. It never programs hardware. Review the constraints, uncovered timing points, clock crossings, board revision and driver match before using a generated image. The paper describes a particular routed image. Changing tool versions, IP or placement may change timing and behavior.

## Project layout

- [rtl](rtl) contains the RTL and board constraints for the Z design. The hardware top is bridge_top_x4. The portable simulation starts at dma_bench_wide.
- [host](host) parses QPR8 records and assembles AV1 sequence and frame headers.
- [linux](linux) contains the optional LPC7 driver, synthetic transport tests and an opt-in hardware comparison. Run ./linux/build.sh test to check the split scanner without hardware.
- [paper](paper) contains the IEEEtran project and the precompiled report. Run ./paper/build.sh to rebuild it.

Generated files go under build/ by default. The main project license is [0BSD](LICENSE). The Linux driver and associated GPL-marked sources have [their own license](linux/COPYING).
