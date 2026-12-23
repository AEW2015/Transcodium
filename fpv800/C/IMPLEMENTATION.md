# C on the CertusPro-NX PCIe Bridge

## How C keeps LAST on chip

The physical target is the LFCPNX-100 in LFG672, speed grade 9, high-performance 1.0 V, Industrial. The measured B inputs and C inputs differ only in `ingress_pair.sv`, `last_ram.sv` and the source manifest. C keeps the native LAST encoder lane, the PCIe endpoint, the clock generators, the crossings, the DMA shell and the original constraints. The ingress accepts one unsplit LPC7 request per frame. Bit 61 requests a key. The host supplies native I420 in superblock order followed by neutral transport padding. The FPGA contains neither of the source tree's spatial scalers.

The codec consumes the collocated 16×16 reference block before replacing it. The RAM holds one picture in place. Bit 0 of the **block** index selects the bank. Each bank sees sequential addresses `17 * floor(block / 2) + beat`. The first 16 beats carry the reconstructed luma columns. The final beat stores U and V in 16 of its 128 bits. Keeping the padding preserves the controller interface and avoids another chroma datapath.

| Native input | Padded | Blocks | 128-bit words per bank | LAST bytes per picture | Read plus write at 30 inter frames/s |
|---|---|---:|---:|---:|---:|
| 640×360 | 640×384 | 960 | 8,160 | 261,120 | 15.6672 MB/s |
| 854×480 | 896×512 | 1,792 | 15,232 | 487,424 | 29.24544 MB/s |

The bandwidth figures count logical LAST payload transfers, including alignment. A key writes without reading a prior picture. For a 30-picture GOP, average bandwidth is the inter-only figure multiplied by 59/60. The fixed LPC7 transport costs 94.0032 MB/s inbound and 15.72864 MB/s outbound at 30 fps before PCIe overhead. It carries native input, tile data, checks and padding. No reference picture crosses PCIe.

Four SP512K macros in 16,384×32 mode supply one 128-bit bank for even blocks. Thirty depth banks of four 512×36 PDPSC16K macros supply 15,360×128 bits for odd blocks. Each group uses the payload widths 36, 28, 36 and 28. Their combined logical capacity is 507,904 bytes. The 480p picture leaves 1,152 rows in the even bank and 128 in the odd bank. A 540p picture would need 18,360 words per bank and is unsupported by this bitstream.

The peak acceptance rate is one 128-bit transfer per cycle per bank at 83⅓ MHz, or 1.333 GB/s per bank. The scheduler grants writes first on same-bank conflicts. The four-credit read FIFO holds prefetched data while the lane is busy. Both EBR and LRAM controls use the codec clock. Synplify warns that inferred EBRs do not provide read/write conflict checks. The RTL excludes same-bank read and write commands in one cycle. Synplify also merged the identical registers holding checksum input and RAM write data. The output checksum observes the ordered replacement beats. It does not by itself validate the RAM read path. Reset, transport faults or a size change require a key before further inter prediction.

## Implementation results

Radiant 2026.1.0.37.0 mapped the complete endpoint and codec with no dropped constraints. The map and netlist checks are in [implementation.json](implementation.json). The LAST hierarchy includes the controller, bank muxes, FIFO and storage.

| Resource | Full C | Available | LAST hierarchy | Full B |
|---|---:|---:|---:|---:|
| LUT4 | 28,708 | 79,872 | 3,306 | 25,435 |
| SLICE registers | 18,309 | 79,872 | 786 | 17,385 |
| EBR | 149 | 208 | 120 | 29 |
| LRAM | 5 | 7 | 4 | 1 |
| MULT9 equivalents | 153 | 312 | 0 | 153 |
| ACC54 | 16 | 78 | 0 | 16 |

The multiplier count is 76 physical 18×18 multipliers and one 9×9. C retains the existing upper queue in the fifth LRAM. The mapped memory cells in the table also include the input strip, entropy state, handoff queues and tile buffering.

The [requester validation](verify/results.json) includes 111 simulated pictures, including 17 keys. Its 26 elaborated RTL source hashes match the same files in the physical map. The checker compared all 2,184,704 accepted 128-bit reads to the preceding reconstructed LAST and all 40,752,128 replacement bytes to independently decoded pictures, including coded padding. Those read and write observations are internal simulation probes. The physical endpoint exports only a rolling checksum for each picture.

## Timing and released image

The measured image is `build/route5/routed.bit`. Its SHA-256 digest is `0f48f317b44952ed91c0dcd6fb1d3ec289b779b6664a4d1c97ef8fc3679fcec1`. The [implementation CSV](implementation.csv) uses the same metrics as the A/B study, including 27,954 of 39,936 placed SLICE sites. The PCIe DMA domain runs at 250 MHz and the codec at 83⅓ MHz. The final hot-corner timing report quotes 250.000 MHz and 98.941 MHz respectively. The codec's cold-corner report quotes 95.293 MHz. The image uses the original clock generator settings.

| Seed | Setup at 100 °C | Setup at −40 °C | Hold at −40 °C | Disposition |
|---|---:|---:|---:|---|
| 5 | +0.109 ns | +0.098 ns | +0.026 ns | Passed all three corners, DRC and bit generation |
| 1 | −0.002 ns | +0.035 ns | +0.011 ns | Failed one hot setup endpoint |
| 3 | −0.753 ns | −0.456 ns | +0.028 ns | Failed 83 hot and 44 cold setup endpoints |
| 7 | −0.438 ns | −0.289 ns | +0.007 ns | Failed the encoder reset endpoint in both setup corners |

All four full routes used the same mapped UDB. Each retained all 52 routing constraints with zero unrouted connections. Seeds 2 and 6 were temporary backups started in response to negative preliminary estimates. They were stopped during placement after seed 5 cleared all release checks. Neither is a timing sample.

The selected route covers 139,345 of 139,355 counted connections (99.9928%). The ten uncovered status, LED and reset terminals match the inherited set. The pin review found all expected crossing, local synchronizer, reset and payload endpoints. The smallest listed slacks across those groups were +0.765 ns, +0.930 ns and +0.035 ns in table order. The existing 50 ps clock uncertainties and the 3.85 ns and 11.85 ns CDC datapath limits remain in force. Radiant ignored 124 `async_reg` attributes. These timing and pin checks cannot prove metastability margins or complete protocol correctness.

## Reproducing the physical build

Run in this directory on the local build host with the existing licensed Radiant image, local generated IP and an unused output name. The commands below never access the card. `board.py` copies B's generator into the staged tree, recreates its encoder modules and checks the hashes against the measured B build. The map command stages the design automatically. The independent requester tests use the same staged RTL.

```bash
./map.sh map
./launch.sh map
```

The launch script starts seeds 5, 1, 3 and 7 in independent containers. Each writes its own placement and routing logs, expanded endpoint timing report and `route.status`. A zero status indicates successful tool completion. It does not establish timing closure. Before generating a bitstream, inspect the audited setup and hold results. The audit checks placement completion, retained constraints, DMA and codec clocks, the inherited physical terminals, endpoint slacks and CDC coverage. An unsuccessful audit stops `finish.sh` before DRC and bit generation.

```bash
seed=5
python3 -B ../review/audit.py "build/route$seed" --map build/map --before-drc
./finish.sh build/map "build/route$seed"
python3 -B report.py --release "$seed" route5 route1 route3 route7
```

The final command expects all four timing jobs complete and the chosen image present. It compares C's mapped input files with `../B/build/map2`, checks the physical RAM topology, runs the independent endpoint review and emits the signed-off CSV plus JSON. The full per-seed endpoint inventories remain in `build/route*/endpoints.json`. Historical A and B pin-count references are described in the [independent timing review](../review/README.md).
