# Sony reconstruction clock crossing

The experimental RTL sends ordered macroblock admissions, 256-bit chroma coefficient blocks and a drain marker from a 150 MHz producer to 125 MHz reconstruction. The forward FIFO holds 16 tagged records. A second FIFO holds up to two terminal receipts in the reverse direction. The existing HawkEye FIFO provides registered Gray pointers, three receiving synchronizer stages and a read address aligned with the FIFO head. Both domains share reset assertion and release reset through independent local synchronizers. [Reused HawkEye FIFO](../../../../../quartus/prores-hevc-1080p/pcm-rtl/native_stream_async_fifo.sv)

A reconstruction admission establishes the macroblock address and transform class. The receiver checks both fields and the epoch before accepting a coefficient. The final coefficient releases that macroblock. Within an epoch the receiver expects consecutive macroblock addresses. After a terminal drain it requires the next eight-bit epoch, except for the first admission after reset. The producer seals its epoch on DRAIN and waits for the matching terminal receipt. The receiver emits the receipt only after the ordered requests have retired and reconstruction reports quiescence. A reconstruction error stays sticky through the drain, including a fault on the quiescence edge. An epoch with an error can drain accepted work and returns an error receipt. The production caller must use its own pixel and DDR retirement fence before publishing a picture.

The Verilator test uses three unrelated clock phases and separate random source and sink stall sequences. Every burst carries 4,080 admissions and 40,800 complete chroma coefficient payloads, matching the transaction counts from the combined Sony VCL4 model. The content and traffic schedule are synthetic. The scoreboard checks accepted data and tags in order, ready/valid stability, stale admission and coefficient rejection, a late fault during a stalled drain, a fault on the drain edge, and coordinated reset with two queued tokens followed by clean recovery. [Combined Sony control](../luma8_sign_first/sony-au0-luma8-sign-first-cbf-vcl4.json) · [Directed receipt](sony-recon-cdc-directed.json)

| Traffic | Forward records per phase | Peak pending | Exposed 125 MHz clocks | Hidden 125 MHz clocks | Producer full clocks |
| --- | ---: | ---: | ---: | ---: | ---: |
| Sparse, sink ready | 265 | 1 | 1,060 | 0 | 0 |
| Burst, randomized stalls | 44,881 | 16 | 2–3 | 1–2 | 21,394–21,544 |

An exposed clock has a producer-accepted head that the FIFO has yet to make visible while the sink has credit. A hidden clock has the same unpublished head while the sink lacks credit. The sparse test exposes four 125 MHz clocks for every record. The burst exposes only startup visibility delay because the pending queue stays ahead of the consumer. Its producer regularly waits for credits. The first source-domain sample of a committed reverse receipt appears 26.972–32.877 ns after the reconstruction commit.

The boundary test measures when queued work can amortize synchronizer delay. The integrated decoder still needs measured arrival and credit timestamps for macroblock headers, luma and chroma, and any reverse dependencies before applying these results to the 150 MHz throughput projection. A fitted design also needs constraints and routed checks on Gray-pointer skew, synchronizer timing and reset release. [Altera dual-clock FIFO timing guidance](https://docs.altera.com/r/docs/683082/25.1/quartus-prime-pro-edition-user-guide)

Give the test a fresh output directory. It verifies the exact FIFO and combined Sony receipt hashes, builds with one Verilator worker, and writes `result.json` and the three phase logs.

```sh
nice -n 17 python3 -B test_sony_recon_cdc.py "$RECON_CDC_PROOF" --verilator "$VERILATOR"
```
