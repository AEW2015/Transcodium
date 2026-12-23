# AV1 at 800 kb/s for First-Person Flight on a CertusPro-NX FPGA

This technical report uses the IEEEtran conference class in its standard two-column US Letter layout. The project byline follows the earlier Transcodium report. It makes no claim of acceptance or publication by IEEE.

## Build the paper

Run `bash build.sh` in this folder, or upload the extracted project to a TeX editor and compile `main.tex` with pdfLaTeX. Use TeX Live with IEEEtran, Times-compatible fonts, booktabs, cite, amsmath, graphicx, url and hyperref. The bibliography is inline. The supplied vector drawings and generated table rows allow a standalone build without video, FPGA access, Python or network access.

The ZIP includes the compiled PDF and a SHA-256 manifest. Run `sha256sum --check --quiet SHA256SUMS` before rebuilding to verify all original files.

## Read the block diagram

The same area represents one four-input lookup table in each design. Every colored functional block carries a LUT4 count and a fraction of the 79,872 LUT4s on the device. The resource bars have separate denominators. The figure shows logical groups. Routed locations and the size of the memory chips are outside this scale.

The mapped hierarchy is partitioned without overlap. Input and control share one block. The controller includes the LPDDR4 core and its initialization logic. The platform group includes PCIe, DMA and remaining support logic. The manifest in `figures/utilization.json` documents signed instance sums, database hashes and relative source paths. Each vector lists LUT4s, slice registers, EBRs and LRAMs in that order. F and H use the routes radio7 and radio3 respectively.

## Trace the measurements

The accompanying results archive contains the source measurements and an executed notebook. The earlier long-form report covers the same trial. The complete path and reference organization are provided as additional vector diagrams. To regenerate the measurement tables and graphics in the original Transcodium workspace, use `bash pilot/bench/rebuild.sh` from `fpv800`. This numerical replay leaves the FPGA untouched. Reconstructing the drawing from the native reports uses the FPGA diagrams skill, PyCairo, GJS and Poppler. The scripts in the source bundle document this step. Their input reports remain in the original workspace.
