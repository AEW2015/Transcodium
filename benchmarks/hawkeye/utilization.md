# HawkEye FPGA resource utilization

Quartus Prime Pro 26.3 build 114 reported these whole-image counts for the Arria 10 GX `10AX048E4F29E3SG`. Each image includes the board infrastructure and the selected codec route. Device capacity is **183,590 ALMs, 1,431 M20Ks and 1,368 DSP blocks**.

Each entry links to its board or fit receipt. The receipt’s programming image SHA-256 was matched to the `.sof` beside the corresponding Quartus Fitter Summary.

## Board-test images

The cells show **ALMs (percentage of device) / M20Ks / DSP blocks**. The 1080p HEVC → AV1 entry is the 16-credit image used for the ten-minute PIO run. The 1080p HEVC → AVC and HEVC → HEVC entries are the diagnostic images that stopped before producing encoded output.

| Route | 1080p | 1440p | 4K UHD |
| --- | ---: | ---: | ---: |
| ProRes → AV1 | [42,747 (23.3%) / 173 / 66](physical-retimed-bar0.json) | [62,472 (34.0%) / 144 / 38](physical-prores-av1-1440-bar0.json) | [61,420 (33.5%) / 146 / 38](physical-prores-av1-uhd-p8-bar0.json) |
| ProRes → AVC | [43,633 (23.8%) / 147 / 64](physical-prores-avc-bar0.json) | [67,605 (36.8%) / 125 / 36](physical-prores-avc-1440-bar0.json) | — |
| ProRes → HEVC | [43,658 (23.8%) / 147 / 64](physical-prores-hevc-bar0.json) | [67,587 (36.8%) / 126 / 36](physical-prores-hevc-1440-bar0.json) | — |
| HEVC → AV1 | [14,100 (7.7%) / 191 / 4](physical-hevc-av1-1080-pio32-600s.json) | [16,181 (8.8%) / 178 / 4](physical-hevc-wide-jtag.json) | [14,962 (8.1%) / 180 / 4](physical-hevc-av1-uhd-p8-jtag.json) |
| HEVC → AVC | [40,641 (22.1%) / 143 / 2](physical-hevc-avc-1080-transport-1440-bar0.json) | [19,995 (10.9%) / 159 / 2](physical-hevc-avc-1440-bar0.json) | — |
| HEVC → HEVC | [40,285 (21.9%) / 143 / 2](physical-hevc-hevc-1080-transport-1440-bar0.json) | [20,167 (11.0%) / 159 / 2](physical-hevc-hevc-1440-bar0.json) | — |
| AVC → AV1 | [13,084 (7.1%) / 153 / 2](physical-avc-av1-bar0.json) | [12,907 (7.0%) / 191 / 2](physical-avc-av1-1440-bar0.json) | — |
| AVC → AVC | [13,485 (7.3%) / 126 / 0](physical-avc-avc-bar0.json) | [16,889 (9.2%) / 165 / 0](physical-avc-avc-1440-bar0.json) | — |
| AVC → HEVC | [13,422 (7.3%) / 126 / 0](physical-avc-hevc-bar0.json) | [17,112 (9.3%) / 165 / 0](physical-avc-hevc-1440-bar0.json) | — |

## Additional fitted images

The instrumented trace ran on the board. The fitted native DMA candidates and the listed common PR images have setup violations.

| Image | ALMs | M20Ks | DSP blocks |
| --- | ---: | ---: | ---: |
| [1080p HEVC → AVC instrumented trace](physical-hevc-avc-1080-first-au-trace-jtag.json) | 42,475 (23.1%) | 143 (10.0%) | 2 (0.1%) |
| [1080p HEVC → AVC first-invalid CSR relay](hevc-avc-1080-first-invalid-csr-relay-fit.json) | 42,858 (23.3%) | 146 (10.2%) | 2 (0.1%) |
| [1080p HEVC → AVC native DMA with Bank A row registers](hevc-avc-1080-native-row-register-fit.json) | 44,508 (24.2%) | 192 (13.4%) | 2 (0.1%) |
| [1080p HEVC → AVC native DMA with the octet reader](hevc-avc-1080-native-octet-read-fit.json) | 38,767 (21.1%) | 153 (10.7%) | 1 (0.1%) |
| [1080p HEVC → AVC native DMA with explicit row memory and registered address offers](hevc-avc-1080-native-ar-lookahead-fit.json) | 15,522 (8.5%) | 167 (11.7%) | 1 (0.1%) |
| [1080p HEVC → AVC with early band-base calculation and staged C2H validation](../../loadouts/hawkeye/quartus/hevc-avc-1080p-native-duplex-band-base-c2h-validation/timing/routed-receipt.json) | 15,472 (8.4%) | 167 (11.7%) | 1 (0.1%) |
| [1080p ProRes → AV1 native DMA](prores-av1-1080-native-pio-offer-fit.json) | 69,516 (37.9%) | 231 (16.1%) | 129 (9.4%) |
| [1080p ProRes → AV1 with registered Bank A read head](prores-av1-1080-native-read-head-fit.json) | 69,379 (37.8%) | 229 (16.0%) | 129 (9.4%) |
| [1080p ProRes → AV1 with PCIe link capture placement and PIO register cuts](prores-av1-1080-native-link-pio-v2-fit.json) | 69,264 (37.7%) | 229 (16.0%) | 129 (9.4%) |
| [1080p ProRes → AV1 with split BAR completion and write-ID capture](prores-av1-1080-native-bar-write-id-v3-fit.json) | 69,297 (37.7%) | 229 (16.0%) | 129 (9.4%) |
| [1080p ProRes → AV1 with DDR readback comparison capture](prores-av1-1080-native-readback-verify-v4-fit.json) | 69,376 (37.8%) | 229 (16.0%) | 129 (9.4%) |
| [1080p ProRes → AV1 with write admission checks and the eight-bit LEVEL lookup](prores-av1-1080-native-write-admission-v5-fit.json) | 69,323 (37.8%) | 229 (16.0%) | 129 (9.4%) |
| [1080p ProRes → AVC native DMA](prores-avc-1080-native-combined-fit.json) | 71,391 (38.9%) | 217 (15.2%) | 128 (9.4%) |
| [1080p HEVC → AV1 native DMA](hevc-av1-1080-native-early-w-h2c-phy-fit.json) | 13,337 (7.3%) | 197 (13.8%) | 2 (0.1%) |
| [1080p HEVC → AV1 with registered lease retirement and Bank A address check](hevc-av1-1080-native-lease-address-fit.json) | 13,331 (7.3%) | 197 (13.8%) | 2 (0.1%) |
| [1080p HEVC → AV1 with registered H2C request length and PIO reply data](hevc-av1-1080-native-lease-address-v3-fit.json) | 13,345 (7.3%) | 197 (13.8%) | 2 (0.1%) |
| [1080p HEVC → AV1 with transmit data and Bank A read-head register cuts](hevc-av1-1080-native-lease-address-v4-fit.json) | 13,352 (7.3%) | 195 (13.6%) | 2 (0.1%) |
| [1080p HEVC → AV1 with link and PIO offer register cuts](hevc-av1-1080-native-lease-address-v5-fit.json) | 13,316 (7.3%) | 195 (13.6%) | 2 (0.1%) |
| [1080p HEVC → AV1 with V6 PCIe capture sites and V5 optimizer settings](hevc-av1-1080-native-lease-address-v6-baseline-optimizer-fit.json) | 13,426 (7.3%) | 195 (13.6%) | 2 (0.1%) |
| [1080p HEVC → AV1 with 44 PCIe capture sites](hevc-av1-1080-native-lease-address-v6-residual-pcie-fit.json) | 13,440 (7.3%) | 195 (13.6%) | 2 (0.1%) |
| [1080p HEVC → AV1 with AW qualification and separated PCIe transmit priority](hevc-av1-1080-native-lease-address-v6-aw-link-fit.json) | 13,585 (7.4%) | 195 (13.6%) | 2 (0.1%) |
| [1080p HEVC → AV1 with measured PCIe capture and completion placements](hevc-av1-1080-native-aw-link-residual-placement-fit.json) | 13,564 (7.4%) | 195 (13.6%) | 2 (0.1%) |
| [1080p HEVC → AV1 with the RX29 completion and receive-valid placements](hevc-av1-1080-native-rx29-valid-placement-fit.json) | 13,549 (7.4%) | 195 (13.6%) | 2 (0.1%) |
| [UHD ProRes → AV1 native DMA](prores-av1-uhd-native-row-retime-fit.json) | 31,988 (17.4%) | 194 (13.6%) | 34 (2.5%) |
| [Common PR V13 with its boot persona](pr-common-v13-fit.json) | 42,657 (23.2%) | 154 (10.8%) | 66 (4.8%) |
| [Common PR V14 with its boot persona](pr-common-v14-fit.json) | 42,686 (23.3%) | 154 (10.8%) | 66 (4.8%) |
| [Common PR V15 with its boot persona](pr-common-v15-fit.json) | 42,659 (23.2%) | 154 (10.8%) | 66 (4.8%) |
| [Common PR V16 with its boot persona](pr-common-v16-fit.json) | 42,692 (23.3%) | 154 (10.8%) | 66 (4.8%) |
| [Common PR V17 with its boot persona](pr-common-v17-fit.json) | 42,615 (23.2%) | 154 (10.8%) | 66 (4.8%) |
| [Common PR V18 with its boot persona](pr-common-v18-fit.json) | 42,692 (23.3%) | 154 (10.8%) | 66 (4.8%) |
| [Common PR V19 with its boot persona](pr-common-v19-fit.json) | 42,651 (23.2%) | 154 (10.8%) | 66 (4.8%) |
| [Common PR V20 R2 with its boot persona](pr-common-v20-r2-fit.json) | 42,629 (23.2%) | 154 (10.8%) | 66 (4.8%) |
| [Common PR V20 R3 with its boot persona](pr-common-v20-r3-fit.json) | 42,700 (23.3%) | 154 (10.8%) | 66 (4.8%) |
| [Common PR V20 R4 with its boot persona](pr-common-v20-r4-fit.json) | 42,718 (23.3%) | 154 (10.8%) | 66 (4.8%) |

The board-test images use **10 of 12 high-speed transceiver channels** in each direction. The largest serial route diagnostic is 1440p ProRes → AVC at **36.8% of device ALMs**.

## Current native camera and acceptance images

| Image | ALMs | M20Ks | DSP blocks | Worst setup | Evidence |
| --- | ---: | ---: | ---: | ---: | --- |
| Original Blackmagic → restricted AV1 | 69,714 (38.0%) | 229 (16.0%) | 129 (9.4%) | +0.039 ns | [Fit](blackmagic-lt-p1-run-prefix-fit.json) · [96-picture board run](physical-blackmagic-lt-av1-1080-diagnostic.json) |
| Original Blackmagic → q118 AV1 block-RAM image | 137,980 (75.2%) | 754 (52.7%) | 546 (39.9%) | −11.120 ns | [Fit endpoints](blackmagic-lt-p1-q118-block-ram-endpoints.json) |
| Original Blackmagic → HEVC C6 | 71,059 (38.7%) | 219 (15.3%) | 128 (9.4%) | −0.472 ns | [Fit endpoints](blackmagic-lt-p4-response-cut-endpoints.json) |
| Original Blackmagic → HEVC C7 | 72,014 (39.2%) | 219 (15.3%) | 128 (9.4%) | −0.217 ns | [Fit and paths](blackmagic-lt-p4-c7-fit.json) |
| HEVC → AV1 with joined BAR read stage | 13,543 (7.4%) | 195 (13.6%) | 2 (0.1%) | −0.127 ns | [Fit and named paths](hevc-av1-1080-native-joined-bar-read-fit.json) |
| HEVC → AVC with verification and C2H response stages | 13,806 (7.5%) | 175 (12.2%) | 1 (0.1%) | −1.350 ns | [Fit and named paths](hevc-avc-1080-native-verify-response-fit.json) |
| Common PR V20 R5 with its boot persona | 42,713 (23.3%) | 154 (10.8%) | 66 (4.8%) | −0.142 ns | [Fit and named paths](pr-common-v20-r5-fit.json) |
| Common PR V20 R6 with its boot persona | 41,835 (22.8%) | 162 (11.3%) | 66 (4.8%) | −0.115 ns | [Fit and named paths](pr-common-v20-r6-fit.json) |
