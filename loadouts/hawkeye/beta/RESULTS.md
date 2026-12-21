# HawkEye H.265 V11d test results

The December 20, 2026 hardware tests covered two operator-confirmed cold starts of the same card. Each used one SRAM load and a warm Linux reboot to enumerate the endpoint. Both starts passed the clock checks, both DDR4 calibrations and the startup scratch tests. Startup took 968 and 970 ms. The scratch tests cover a limited memory region. Power removal was confirmed by the operator, and the first series was correlated to its boot records retrospectively.

## File jobs and discard loads

Each series opened the device 11 times without reprogramming between jobs. A concurrent client received Busy. New clients succeeded after cancellation and process termination. The two series completed **114,754 requests**, including four interrupted requests checked by counters only. The device was parked with no owner and bus mastering off at handoff.

| Job per series | Frames | PCIe seconds, first / second | Total seconds, first / second | Mean VMAF | Audio |
| --- | ---: | ---: | ---: | ---: | --- |
| Camera, first open | 135 | 0.929 / 0.928 | 2.779 / 2.778 | 88.21 | AAC |
| Bunny | 900 | 8.327 / 8.327 | 14.768 / 14.783 | 91.68 | AAC |
| Minute | 1,800 | 9.174 / 9.153 | 16.785 / 16.746 | 93.33 | Silent |
| Load, one pass | 18,000 | 125.040 / 124.822 | 195.992 / 196.155 | — | Discard |
| Load, two passes | 36,000 | 250.776 / 250.665 | 321.849 / 319.016 | — | Discard |

The table omits the other six camera ownership cases per series. Both captures of each clip matched the reference HEVC picture hashes and MP4 bytes. Two decoders agreed on the output pixels. The RTL comparisons covered 2,835 pictures and 914 simulated handoffs. Longer clips used 90-frame model partitions. The [machine-readable results](results.json) include output digests, per-job timings and audio offsets. The input recordings and output videos are excluded.

Bunny missed the five-second processing target both times. Minute met the ten-second PCIe target and exceeded ten seconds for the whole API call. PCIe time includes DMA, host verification and driver overhead. It cannot isolate FPGA utilization. Total time also includes input checks and packaging.

The four discard calls processed six ten-minute passes, or 108,000 verified frames. They took 751.303 seconds in the PCIe intervals and 1,033.013 seconds overall, averaging 143.75 and 104.55 frames/s respectively. Sixty minutes describes the source duration. Continuous operation for an hour, sustained throughput, arbitrary input, flash boot and automatic recovery remain unqualified.

## Routed timing and fit

Quartus Prime Pro 26.3.0 Build 114, Arria 10 10AX048E4F29E3SG, seed 7. The [fit summary](reports/hawkeye_prores_av1_fit.fit.summary) reports 123,889 of 183,590 ALMs, 877 of 1,431 RAM blocks and 1,028 of 1,368 DSP blocks.

| Check | Worst slack, ns | Total negative slack, ns | Worst corner |
| --- | ---: | ---: | --- |
| Setup | +0.028 | 0.000 | Slow 900 mV 100 °C |
| Hold | +0.015 | 0.000 | Fast 900 mV 0 °C |
| Recovery | +0.419 | 0.000 | Slow 900 mV 100 °C |
| Removal | +0.156 | 0.000 | Fast 900 mV 0 °C |
| Minimum pulse width | +0.121 | 0.000 | Slow 900 mV 0 °C |

The [timing summary](reports/hawkeye_prores_av1_fit.sta.summary) covers four corners. All 14 [reviewed placement sites](reports/locations.tsv) matched. All 12,828 PCIe boundary measurements were nonnegative. Setup and hold margins are narrow.

PCIe PERST remains partially constrained. The coverage review found one input with 39 physical path pairs, including one duplicate of the prior 38 logical pairs. Six ignored vendor constraints remain. Quartus selected 1.2 V for DDR clock pins D15 and L3. PCIe AER counters were unavailable. These limitations apply to the supervised beta.
