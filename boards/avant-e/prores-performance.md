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

## Board replay

The baseline ran at 50 MHz with FT601 enumerated at USB High Speed. Two runs alternating the same two generated inputs each produced 120 exact pictures and 254,280 exact bytes at 5 fps, with zero missed deadlines. Median round trips were 173.85 and 173.92 ms. The original 30 fps submission missed its deadline budget and stopped at picture 40 on a byte mismatch. The Boat crop matched the ProRes input checksum but diverged at the baseline's UHD output checksum.

## Plan to qualify 30 fps

1. Run the generated two-picture control at each timing-closed operating point, then repeat with a fixed 33.33 ms budget. Record delivered cadence, verified pictures, median and p99 round trip, and deadline misses in the table above.
2. Verify at least six distinct camera pictures. The Boat crop exercises a 159,362-byte access unit that fits the current mailbox. Capture the first differing stage or checksum on errors.
3. Measure the time from accepted input through transform, block accumulation, and AV1 emission. If the direct parallel profile exceeds the frame budget, use those measurements to choose between additional ProRes transform throughput and overlap between successive pictures.
4. Run the existing ten-minute cadence gate after the short control has byte-exact output and zero missed deadlines.

See the [board guide](README.md#prores-422-standard-to-av1) for the fixture generator, RTL replay and hardware replay commands. Bitstreams, media and full logs are generated locally.
