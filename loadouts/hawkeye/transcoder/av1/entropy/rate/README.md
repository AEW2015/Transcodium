# Closed-loop Blackmagic rate diagnostic

The rate probe verifies DC prediction, transform, quantization, reconstruction, and coefficient entropy events on the first six original Blackmagic pictures from the 1080p P1 FPGA scaler simulation. It captures only coefficient event handshakes accepted from RTL. The event replay interleaves Y, U, and V in each 32×32 coding unit, resets CDFs at both tile boundaries, and uses causal neighboring DC signs and square transform-block skip contexts. LibAOM range-codes those events to estimate the coefficient payload before partition, mode, transform-type, and framing bytes.

| Qindex | Mean VMAF | Fifth percentile | Max coefficient bytes per tile | Max coefficient bytes per frame |
| --- | ---: | ---: | ---: | ---: |
| 120 | 91.27 | 90.27 | 29,087 | 57,593 |
| 124 | 90.62 | 89.81 | 26,866 | 53,268 |

Qindex 120 is the first hardware pilot setting. It leaves 3,681 bytes in the 32 KiB tile buffer and 7,943 bytes under the 64 KiB frame limit for the sampled pictures before adding other syntax. Qindex 124 provides a higher-margin fallback. These quality scores use reconstructed pixels, and the byte counts come from software range coding of RTL coefficient events. The byte replay weights the DC sign context by the visible 4×4 units at the bottom edge. The cycle counters cover the RTL snapshot and a serial testbench with stalls. The joined q120 OBU test measures complete packet size and decoded quality. [Rate receipt](closed-loop-budget-receipt.json) · [Blackmagic P1 scaler receipt](../../../../../../benchmarks/hawkeye/blackmagic-lt-1080-scaler-60-rtl.json) · [Joined camera OBU test](../../mode/README.md)

## Reproduce

Supply the original-camera P1 scaler capture as visible 1920×1080 NV12, the pinned libaom 3.8.2 source and static library build, Verilator, and FFmpeg with libvmaf. The driver runs each transform size and qindex serially. It writes hashes, logs, and the rate receipt to a new directory. The raw reconstruction and event traces are temporary by default. Pass `--private-captures "$PRIVATE_CAPTURE_DIRECTORY"` only to retain those files in a new private directory.

```sh
python3 loadouts/hawkeye/transcoder/av1/entropy/rate/run_closed_loop_rate.py \
  "$SCALER_NV12" "$RATE_RECEIPT_DIRECTORY" --libaom-source "$AOM_SOURCE" \
  --libaom-build "$AOM_BUILD" --verilator "$VERILATOR" --ffmpeg "$FFMPEG"
```
