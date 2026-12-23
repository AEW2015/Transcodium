# Short LPC7 host input for the 480p30 F and H encoders

[Transport constants and source hashes](transport.json) · [Checked comparisons](verified.json) · [F patch](F.patch) · [H patch](H.patch) · [Test driver changes](driver/lpc7.patch)

## Transfer contract

The test path transfers the first 1,150,976 bytes of exactly the same host buffer. It keeps all 1,792 coded 16 × 16 blocks in Morton order. Every block has 384 I420 sample bytes and 256 neutral bytes. At 854 × 480 the last 4,096 bytes remain neutral and must pass the existing ingress check. The FPGA still receives the native input. Visible boundaries, frame IDs, codec settings and all LAST storage formats are unchanged by the transport patch.

| Quantity per picture | Prior MIX | Short transport |
|---|---:|---:|
| Host input bytes | 3,133,440 | 1,150,976 |
| 128-byte PCIe reads | 24,480 | 8,992 |
| Input DWORD count | 783,360 | 287,744 |
| Final input DWORD index | 783,359 | 287,743 |
| Output DWORD count | 131,072 | 131,072 |
| Output envelope bytes | 524,288 | 524,288 |

The change avoids 1,982,464 host input bytes per picture. Only the configured input length and request count in `dma_bench_wide.sv`, and the exact end and completion tests in `ingress_pair.sv`, change. These controls still reject an unexpected transfer length. The existing split and pilot restrictions, tag credits, address checks, fence, frame ID, prefix, envelope and footer checks are retained.

Call `again.astra.stage.apply(rtl, arch)` on a private copy of `next/cad/F/mix/rtl` or `next/cad/H/mix/rtl` before staging further codec edits. The overlay requires the original file hashes, exact replacement counts and expected output hashes. The P6 trial also checks the Sol stage source digest and overlays its separate allocation policy in `last_stream.sv`.

## Reference and test driver

The separate test module [driver/lpc7.ko](driver/lpc7.ko) targets the installed 7.0.0-48-generic Linux headers. Its source version is `CCD145D6D9E72C7E28D5C68`. The original module has source version `47704A471F952A5A2167B2B`. Its original source and binary hashes are in [driver/inputs.json](driver/inputs.json). The only semantic change is `LPC7_BYTES` in the header. The separate module description gives the test binary a distinct identity. The module name, ioctl numbers, request fields, 4 MiB host allocations and output validation stay fixed. Caller code must check 287,744 input and 131,072 output DWORDs with the short driver, and keep the 783,360 input count for the original driver.

The checker compares the two binaries with GNU objdump including relocations. Exactly three instruction operands change. These set the copy-from-user byte count, program the BAR frame size and compare completed input words. The kernel build warned about the unavailable pahole tool and skipped BTF generation without vmlinux. The recorded module metadata passed the local vermagic check. This work did not install or load either module or access a device.

## Cycle-accurate comparison

The Verilator models include the full requester, FIFO crossings, encoder, on-chip F storage or H AXI controller, and output writer. The H testbench supplies a stalled AXI memory model with refresh pauses. The host endpoint model reorders completions, splits alternate 128-byte responses and injects transmit stalls. It monitors all request addresses, tag reuse, exact end marks, LAST reads and replacements, zero-prefix release, final fence, BAR counters and status. Simulated clocks run at 250 MHz for the DMA path and one third that frequency for the codec.

Both inputs were the first two native frames of Bando, with the same Sol preprocessing, gain 1, motion price 5 and allocation 15 as the earlier MIX board captures. The test issues a keyframe followed by an inter frame. Times below are simulated requester cycles divided by 250,000. They exclude the software stack and radio.

| Path | Original MIX, ms | Short transport, ms | Savings, ms | Short with Sol P6, ms |
| --- | ---: | ---: | ---: | ---: |
| F key | 12.659672 | 4.729812 | 7.929860 | 4.730760 |
| F inter | 12.960808 | 5.060768 | 7.900040 | 5.062576 |
| H key | 12.659884 | 4.730072 | 7.929812 | 4.730972 |
| H inter | 13.199200 | 5.306896 | 7.892304 | 5.301392 |

The original and short transports produced identical AV1 streams across F and H. The two packets contained 3,223 and 3,209 bytes. Both sizes and both LAST checks matched the stored full-length board records. Sol P6 changes allocation, yielding 3,264 and 3,284 bytes with the same stream on both memory paths. For every pair, dav1d and libaom decoded all uncropped pixels identically and reproduced each simulated LAST write byte for byte. A two-frame replay establishes neither full-program rate compliance nor a quality improvement.

Each short policy passed 16 rejection cases. Each memory path rejected the original byte count before issuing a read, a cold inter frame, an inter frame after reset, corruption in the first and final record padding, and corruption at either end of the final neutral page. H also rejected injected write-readback and prior-reference corruption without committing the bad frame. Rejections exposed no tile data. Some late failures had already written up to the allowed all-zero 122,880-DWORD prefix. A rejection trace ends at detection of the error status. These simulations do not test kernel timeout handling, electrical link behavior or physical memory training.

## Reproduction

Run in this directory on the same checkout with the local offline container and the existing notebook environment. The archive retains the requester manifests, test traces and binary hashes. Temporary pictures, output packets and simulator object trees are deleted after use.

```sh
sha256sum --check --quiet SHA256SUMS
python3 -B audit.py
./driver.sh
./build.sh F_before H_before F H F_p6 H_p6
./verify.sh before
./verify.sh
SOL_MODE=6 ./verify.sh
python3 -B audit.py
```

`driver.sh` performs a private build only. `audit.py` checks the original and staged driver digests, sim input manifests reconstructed from source, test byte counts and decoder equivalence. A repeated run may produce different wall times. All numeric comparisons above use simulator clock counts.
