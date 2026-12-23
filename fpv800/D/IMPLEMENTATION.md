# D physical implementation

## Change from C

D keeps C's native 640×360 and 854×480 encoder, the stored LAST picture, all eight size and cadence profiles, the PCIe endpoint, DMA shell, pin constraints and clocks. Only the synthesized contents of `ingress_pair.sv` differ in the map manifest. The generator checks the original C manifest and source hashes, stages a local copy, applies the [transport experiment](../C/latency/README.md) and fixes the two controls in RTL. The assertions at the end of the module run in Verilator. The input and result validation logic remains active in hardware.

The transport carries one standard unsplit LPC7 transaction per picture. A block's 96 native Y/U/V DWORDs are followed by 64 neutral DWORDs of `0x80808080`. Each 640-byte record occupies five 128-byte PCIe packets. Moving the padding spaces adjacent arrivals and reduces input stalls when the encoder is busy. The input ring receives only the first 96 DWORDs. Neither the new padding nor the remaining transport tail affects resolution. The FPGA validates both.

| Native raster | Blocks | Bytes in records | Relocated neutral bytes | Remaining transport tail |
|---|---:|---:|---:|---:|
| 640×360 | 960 | 614,400 | 245,760 | 2,519,040 |
| 854×480 | 1,792 | 1,146,880 | 458,752 | 1,986,560 |

The result begins with 61,440 zero 64-bit words, equal to 491,520 bytes or 3,840 128-byte packets. This lets the DMA return empty space while the card consumes input. It can start only after a valid descriptor and the first complete record, including neutral padding. Pixel data, tile bytes, LAST updates and the completion marker cannot enter the prefix. The true payload is held until the declared input length, final marker, lane completion and entropy byte are accepted. A fault can leave zeros in the result buffer. The host checks for successful completion, all prefix bytes, length, frame identity and metadata. It extracts the LAST checksum for independent comparison against the decoded picture. Use the D host adapter. The inner profile footer still has C's tag.

The transfer sizes remain 3,133,440 bytes in and 524,288 bytes out, or 94.0032 and 15.72864 MB/s respectively at 30 fps before PCIe overhead. LAST remains local in four SP512K and 120 PDPSC16K primitives. Both spatial scalers remain excluded. The native raster, reference layout and tile budget match C. Changing the input schedule can change byte feedback relative to block dispatch. Compare actual output bytes and deadline measurements in the hardware runs.

## Mapping and requester checks

Radiant 2026.1 mapped the full PCIe endpoint and codec to the LFCPNX-100 in LFG672 with the speed-grade 9 high-performance 1.0 V and industrial settings. The [implementation receipt](implementation.json) records the input digest comparison, netlist memory modes and RAM hierarchy. The optimization adds 81 LUT4s and reduces the register count by 28 relative to C. The number of packed SLICE sites is unchanged.

| Resource | D | C | Capacity |
|---|---:|---:|---:|
| LUT4 | 28,789 | 28,708 | 79,872 |
| SLICE registers | 18,281 | 18,309 | 79,872 |
| Placed SLICE sites | 27,954 | 27,954 | 39,936 |
| EBR | 149 | 149 | 208 |
| LRAM | 5 | 5 | 7 |
| MULT9 equivalents | 153 | 153 | 312 |
| ACC54 | 16 | 16 | 78 |

The [offline requester test](verify/README.md) covers 38 regular pictures and 10 archived camera pictures across the two native sizes. Its 26 elaborated RTL files match the corresponding map inputs. The observed LAST replacement records total 17,286,144 bytes. Both libdav1d and libaom matched the reconstructed pictures including padding. The requester rejected 14 malformed inputs. Those tests exercise the same synthesized source variant under simulated clocks and PCIe transactions.

## Routed timing and bitstream

The released seed 7 image is `build/route7/routed.bit`. Its SHA-256 is `116a063731d32dd07fdfcbc151ab17255053b158e16399ba6a13ada3466819eb`. The [CSV](implementation.csv) has one row for this release. The [JSON](implementation.json) retains all four routes, including the addresses of the worst pins, three timing corners, report digests and the exact verification receipt hashes.

| Seed | Setup 100 °C | Setup −40 °C | Hold −40 °C | Outcome |
|---|---:|---:|---:|---|
| 7 | +0.106 ns | +0.106 ns | +0.015 ns | Passed timing, DRC and bit generation |
| 5 | −0.150 ns | −0.048 ns | +0.028 ns | Failed 40 hot and 3 cold setup endpoints |
| 1 | −0.345 ns | −0.127 ns | +0.017 ns | Failed 3 hot and 2 cold setup endpoints |
| 3 | −0.023 ns | +0.104 ns | +0.014 ns | Failed one hot setup endpoint |

Each route used the same mapped UDB and retained all 52 routing constraints. All nets were routed. The three failed seeds stopped after timing. The released route reports 250.000 MHz for DMA and 100.060 MHz for the codec in the hot setup model. The actual clock settings remain 250 MHz and 83⅓ MHz. The worst setup endpoint was `generation_reg[62]` in the DMA engine at both temperatures. The worst hold slack occurred on the result FIFO's distributed RAM write address.

The accepted timing report covered 139,505 of 139,515 counted connections (99.9928%). The same ten status, reset and LED terminals were uncovered as in C. The review found all expected control, reset and payload pins. Their minimum slacks were +1.056 ns, +1.189 ns and +0.015 ns in table order. Radiant ignored 124 `async_reg` attributes. The original clock uncertainty and path constraints are unchanged. The pin and static timing checks do not establish metastability failure rates.

## Reproduction

Run in this directory with the frozen C build and its latency experiment present. The scripts use the installed Radiant 2026.1 image, generated PCIe and PLL wrappers and existing license. They do not access the board. Use a fresh output directory. The source manifest and the synthesis scripts are checked against the measured C design before starting the four routes.

```bash
./map.sh map
./launch.sh map
```

Each route runs asynchronously. A zero in `build/route*/route.status` records completion of placement, routing and the expanded timing command. The endpoint review and vendor timing results determine acceptance. Set `seed` to a passing seed after checking the reports. `finish.sh` requires a fresh candidate without an existing bitstream and repeats timing review before DRC and bit generation.

```bash
seed=7
python3 -B ../review/audit.py "build/route$seed" --map build/map --before-drc
./finish.sh build/map "build/route$seed"
python3 -B report.py --release "$seed" route7 route5 route1 route3
```

The final report command expects all four route reports. It can also run against just the released route while other seeds complete. It compares the mapped source hashes against C, verifies the memory primitive modes, checks the geometry and rate tables, and verifies the independent control and payload endpoint inventories. See the [review procedure](../review/README.md) for details of the inherited asynchronous crossings and unconstrained pins.
