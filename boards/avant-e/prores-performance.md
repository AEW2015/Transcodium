# Avant-E ProRes to AV1 performance

The qualification workload is progressive 3840×2160 ProRes 422 Standard to 1920×1080 AV1 over FT601. The current AV1 profile emits independent restricted key pictures. Every replay compares the AV1 bytes against the software oracle. Hardware runs also check decoded frames with dav1d and libaom.

## RTL replay

Verilator exercises the production command path with seeded input, output, and AXI stalls. The table reports the mean of the two generated pictures. Each simulation checked all decoded or scaled pixels against conventional ProRes decode and the independent scaler. For the direct profiles, the testbench checks each pixel by its plane and coordinates before it enters the block accumulator.

| Profile | Cycles per picture | Difference from baseline | Time at 100 MHz |
| --- | ---: | ---: | ---: |
| `prores` | 8,349,152 | baseline | 83.49 ms |
| `prores_fast` | 6,291,830 | −24.6% | 62.92 ms |
| `prores_direct` | 4,639,334 | −44.4% | 46.39 ms |
| `prores_parallel` | 2,974,813 | −64.4% | 29.75 ms |

The clock-normalized times are cycle counts divided by 100 MHz. Transport and physical timing are measured separately. The 159,362-byte cropped and padded Boat picture matched the RTL raster and all 3,921 AV1 bytes with all three early-scale profiles. The parallel case took 3,065,546 cycles for the Boat picture.

A separate counter probe measured about 2.826 million cycles from command reset to the decoded-frame commit on the parallel profile. AV1 emission finished at 2.971 million cycles. The downscaling and block accumulator applied zero cycles of backpressure to the decoder on the two generated pictures. The remaining cycle budget is dominated by ProRes decode.

## Board replay

Both images ran on the same Avant-E and FT601 at USB High Speed. The routed 100 MHz parallel image reported no setup or hold violations across all three corners. The router estimated +0.031 ns setup and +0.010 ns hold slack. The separate 62.5 MHz placement had setup and hold violations and was excluded from the bench replay.

| Profile and clock | Submitted rate | Verified pictures | Verified AV1 bytes | Missed deadlines | Median | P99 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Baseline at 50 MHz | 5 fps | 120 | 254,280 | 0 | 173.85 ms | 174.18 ms |
| Parallel at 100 MHz | 25 fps | 120 | 254,280 | 0 | 30.77 ms | 31.49 ms |
| Parallel at 100 MHz | 28 fps | 600 | 1,271,400 | 0 | 30.80 ms | 30.90 ms |
| Parallel at 100 MHz | 29 fps | 600 | 1,271,400 | 1 | 30.75 ms | 31.28 ms |
| Parallel at 100 MHz | 30 fps | 120 | 254,280 | 0 | 30.74 ms | 30.83 ms |
| Parallel at 100 MHz, observed disk capture | 30 fps | 600 | 1,271,400 | 0 | 30.78 ms | 30.90 ms |
| Parallel at 100 MHz, observed RAM capture | 30 fps | 600 | 1,271,400 | 0 | 30.73 ms | 30.83 ms |
| Parallel at 100 MHz | 30 fps | 1,800 | 3,814,200 | 32 | 30.76 ms | 31.35 ms |
| Parallel at 100 MHz, host pinned | 30 fps | 1,800 | 3,814,200 | 54 | 30.74 ms | 31.43 ms |
| Parallel at 100 MHz | 32 fps | 600 | 1,271,400 | 86 | 30.77 ms | 31.73 ms |

Each run alternated the two generated 93,314-byte and 89,264-byte packets. The repeat baseline produced the same bytes and measured 173.92 ms median. Its earlier 30 fps submission missed the deadline budget and stopped at picture 40 on a mismatch. Moving to the parallel profile reduced the median round trip by about 5.7×.

The extended 30 fps run delivered 29.95 fps and the 32 fps run delivered 32.00 fps. Both returned every expected AV1 packet. In the extended 30 fps run, a host release-to-submit delay peaked at 160.4 ms. Only two transactions individually took longer than the 33.33 ms budget. Pinning the same replay to one CPU delivered 30.00 fps and reduced the maximum release-to-submit delay to 3.33 ms. It still missed 54 deadlines. At 32 fps, the 31.25 ms budget leaves about 0.48 ms above the median round trip for release and host jitter.

The observed 600-picture disk and RAM captures each delivered 30.00 fps and matched every packet and both stock decoders. With `natural.py --observe-host`, the maximum scheduled-release-to-readable times were 31.61 ms on disk and 31.00 ms on RAM. The p99 capture writes were 0.061 ms and 0.030 ms respectively. These runs use the two generated inputs and the same 100 MHz image and USB High Speed link.

The Boat crop still produced the same mismatched AV1 packet on both hardware images. The parallel image accepted all 159,362 compressed bytes with the expected input checksum. It emitted 777,600 addressed HD words with CRC-10 82 against 1012 in RTL and issued zero AXI surface transactions. Camera footage remains open.

## Remaining qualification

1. Extend the generated 30 fps control beyond 600 pictures with bounded host release jitter. Use the CSV to attribute any misses to release-to-submit or submit-to-reply latency.
2. Verify at least six distinct camera pictures. The Boat crop exercises a 159,362-byte access unit that fits the current mailbox. Capture the first differing stage or checksum on errors.
3. Use the stage timings to increase ProRes decode throughput and create more headroom at 32 fps. The parallel transform dominates latency with the generated fixture.
4. Repeat the short 30 fps control on the qualified camera fixture before running the ten-minute 32 fps cadence gate. The plan also retains a separate 40 fps target.

See the [board guide](README.md#prores-422-standard-to-av1) for the fixture generator, RTL replay and hardware replay commands. Bitstreams, media and full logs are generated locally.
