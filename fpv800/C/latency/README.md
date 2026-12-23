# Timing of the on-chip LAST path

This directory holds an offline experiment. The measured C image uses contiguous native samples and returns all result words after the encode. The experimental schedules below require different host packing and ingress logic and have no routing or physical timing evidence.

## Board observations

[Matched estimates](model.csv) use the stored B and C primary receipts for all 16 video windows at each supported size and rate. They exclude the live and prerecorded camera. Each 30 Hz row pools 480 pictures including 16 keys. The paired gap uses the median of per-picture C minus B DMA times. Input hashes agree for each paired clip.

| Native profile | B DMA median | C DMA median | Paired gap | Input stall estimate | Concurrent B writes | Median gap residual |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 640×360 at 30 Hz | 13.093 ms | 13.921 ms | 0.825 ms | 0.483 ms | 0.351 ms | −0.011 ms |
| 854×480 at 30 Hz | 12.866 ms | 14.413 ms | 1.548 ms | 0.913 ms | 0.655 ms | −0.021 ms |

[estimate.py](estimate.py) calculates two contributions, using the fixed LPC7 transfer sizes and the independently recorded ideal-handshake temporal-core cycle counts.

1. The requester takes four 250 MHz ticks per 32-bit input word for its fetch, selection, FIFO acceptance and retirement sequence. Transferring 783,360 words has a 12.53376 ms floor. The 96 words of a native 16×16 block arrive every 128 codec cycles, compared with a median demand of approximately 174 cycles at 360p and 173 at 480p. The 16-block ring and 1,024-word FIFO postpone backpressure. For N blocks, P inserted pad words per block and T whole-picture ideal codec cycles, estimate the last ring wait in DMA ticks as the positive part of `384 + 3 T (N − 16) / N − 4 ((N − 1)(96 + P) + 1024)`. This constant-pace approximation omits variable block effort, RAM read bubbles, synchronized pointer delays and PCIe scheduling.
2. A 128-byte return packet nominally takes 32 data-collection ticks, two scheduling ticks and nine outgoing PCIe beats. B streams the first 272 bytes per block back to host memory during encoding. This overlaps 2,040 packets at 360p or 3,808 at 480p with the input. C keeps these references on chip, then emits the entire 4,096-packet result envelope. At 43 DMA ticks per packet the resulting unhidden tail has a nominal cost of 0.704512 ms.

The residual summarizes per-picture differences and is not the subtraction of independently pooled medians. Absolute C timing is underestimated by 0.123 ms at 360p and 0.184 ms at 480p. Some omitted effects cancel across designs. At 480p the inter-picture gap residual is −0.023 ms and the key-picture residual is +0.119 ms.

## Experimental transport

The input sweep relocates existing `0x80` transport padding between successive complete Y/U/V records. With 64 inserted words, each record occupies exactly five 128-byte packets and spans 213⅓ codec cycles. Each input remains 3,133,440 bytes. The FPGA validates the relocated neutral padding and accepts only the first 96 words per block into the pixel ring.

The optional 480 KiB result prefix is 3,840 full packets of hardwired zeros. A valid descriptor and complete first native record including its interleaved padding are required before the first offer. Only zeros may flow during input. Tile data, the 128-bit LAST check and the metadata remain gated until the entire frame, final padding and terminal marker are accepted, the lane drains successfully and the final entropy byte is valid. A late fault can leave only zero prefix bytes in the host buffer. The trial checks for absence of a successful completion in that case. The host checks all prefix bytes and adjusts the recorded length before applying the original C parser. The total return stays 524,288 bytes.

The proposed schedules redistribute fixed padding. They transfer no reference data, do no spatial processing and do not reduce PCIe traffic. Changing source cadence may alter entropy feedback and therefore packet contents. New physical trials would be needed to establish quality, software costs and deadline behavior.

## Refinement from the RTL

The instrumented simulation exposed additional latency in both designs. [refined.csv](refined.csv) retains the original board intervals and adds two timing terms derived from RTL. The standalone [B driver](../../B/driver.cpp) presents the first row one clock after a plane starts. The physical strip store first starts a read, registers the fetched value and then registers the output. That adds two cycles for each of three planes, or six codec cycles per block. The B inter input also cannot deliver a record before the previous block commits. After the first 128-bit beat has assembled, each of 16 further beats takes four clocks where the ideal test provides one per clock. The incremental 48 cycles per inter block exceed the 164-word arrival interval for some pictures. The key case uses no prior record and its additional 17 half-word output cycles fit inside that interval.

| Median at 30 Hz | C input wait | B output overlap | B input wait | Estimated gap | Measured paired gap | Median gap residual |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 360p | 0.551 ms | 0.351 ms | 0.090 ms | 0.811 ms | 0.825 ms | +0.013 ms |
| 480p | 1.040 ms | 0.655 ms | 0.154 ms | 1.541 ms | 1.548 ms | +0.005 ms |

These remain model-based components of the observed board interval. The revised absolute C medians are about 0.055–0.056 ms below measured timing.

## Verilator results

[All schedules](sweep.csv) and [individual simulated pictures](frames.csv) use the same stalled requester, clocks, fragmented completions and delayed fence as [the original C tests](../verify/README.md). The four baseline cases reproduce the original envelopes and cycle counts exactly. Each schedule uses one key followed by two inter pictures of Bando, beginning at frame 405 at 30 Hz and the first source frame at 15 Hz. The 96 validations reuse these pictures across 32 combinations of geometry, rate and transport. The simulated times below include requester and codec activity. Their scope excludes host packing, software overhead, actual PCIe traffic and wireless transmission.

| Simulated median | Original | 64 inserted words | 480 KiB output prefix alone | Both | Paired saving with both |
| --- | ---: | ---: | ---: | ---: | ---: |
| 360p30 | 13.900 ms | 13.368 ms | 13.189 ms | 12.657 ms | 1.242 ms |
| 480p30 | 14.400 ms | 13.369 ms | 13.689 ms | 12.658 ms | 1.741 ms |
| 360p15 | 14.018 ms | 13.445 ms | — | 12.735 ms | 1.285 ms |
| 480p15 | 14.482 ms | 13.448 ms | — | 12.737 ms | 1.747 ms |

At 480p30, the measured simulation stall counter fell from 257,626 DMA ticks to zero when using 64 pad words. With both changes, the median interval from last DMA input through completion fell from 0.834 to 0.124 ms. The synthetic transmit stalls explain why hiding 3,840 output packets recovered 0.711 ms despite a nominal 0.660 ms for unstalled packets.

At 30 Hz, inserting 32 words left median residual waits of 0.041 ms at 360p and 0.114 ms at 480p. The tested spacings from 40 to 96 words eliminated those waits. **64 words is the candidate for a future build** because it aligns records to five full request packets and affords more margin for content variation than 40. Prefix-only runs preserved all six 30 Hz packets. With 64 input pad words, all six 30 Hz packets changed, consistent with the controller observing entropy feedback at different times. Recheck rate and quality before adoption. Host-side packing and parser costs also require measurement.

[Validation](results.json) covers both independent uncropped decoders and passive reference read/write checks. The trial rejected all nine malformed controls with status `0x81`. Invalid IDs, an inter frame without a reference and malformed first records emitted no DMA result data. A second-record error had already emitted 948 zero bytes at the time of rejection. A final padding error had emitted all 491,520 zeros, including when a prior valid frame left old tile data in RAM. These tests observed no payload bytes or completion fence for failed requests. The monitor permits cancellation of a stalled reference read when the lane asserts its error flag. It continues to prohibit output on fault.

## Reproduction

Run within `C/latency` after the original simulation fixtures and board measurements are available. The generated source tree and executable stay below `build`. The test uses a Verilator-only parameter sweep, with no programming or route jobs. The installed container is limited to two CPUs and 2 GB of RAM.

```bash
py="$HOME/amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/python"
python3 -B estimate.py
bash build.sh
env OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 "$py" -B trial.py -j 2
```
