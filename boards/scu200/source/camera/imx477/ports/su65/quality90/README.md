# Single-tile Q80 with 30-picture refresh

[Build instructions](../../../README.md) · [Resource budget](../README.md) · [Measurements and hashes](measurements.json) · [Paired notebook](../../../camera-paired-fpga-av1.ipynb)

The `quality90g30` encoder keeps the first seven frequency diagonals
of each 16 × 16 luma transform, or 28 coefficients. For each 8 × 8
chroma block it codes the rounded mean residual. This saves arithmetic
and can soften fine color detail. The profile name is a tuning label.
Picture quality varies with the input.

The [worker](worker.sv) reconstructs from the retained coefficients.
A four-slot queue feeds the [entropy engine](entropy/README.md).
The [refresh counter](periodic.py) advances when a good picture retires.
A stalled or rejected picture leaves the count and the LAST reference
in place. Refresh bounds the accumulation of prediction errors.
The [abort regression](tests/README.md) checks retries and keyframes at
indices 0, 30 and 60.

## SCU200 hardware measurements · December 15, 2026

The following are earlier SCU200 Rev B runs with the IMX477 on J31.
The logic ran at 187.5 MHz and the PCIe application at 125 MHz on a
Gen3 ×4 link. The [measurement summary](measurements.json) includes
the original image and report digests for provenance.

| Run | Result |
| --- | --- |
| Live quality clip | 1,800 paired frames at 30.004 fps. Mean VMAF 93.62, fifth percentile 93.50. |
| Endurance | 36,015 consecutive pairs in 1,200.298 sensor seconds. All decoded with libdav1d. |
| Sensor cadence | 30.0042 fps with a maximum gap of 33.328672 ms. Host rate including startup was 30.0027 fps. |
| Stream | 1,201 keyframes, 36,015 Q80 headers, 36,015 distinct raw frame hashes. |
| Payload | 94.55 MB/s combined, including 4.30 Mb/s native AV1. |

The quality run used VMAF v0.6.1 against each picture's exact pre-encoder
I420. This tuning clip measures compression after camera processing.
It does not establish camera color fidelity or a minimum score on unseen
scenes. The endurance run used separate data. The host observed a complete
sequence, but the **strict acceptance check remained incomplete** because
hardware counters for DMA drops and raw overflows were unavailable.

## Earlier integrated routes

| SCU200 image | Setup slack | Hold slack | Fully routed nets | Routing errors |
| --- | ---: | ---: | ---: | ---: |
| J31 paired camera | +0.393 ns | +0.010 ns | 54,538 / 54,538 | 0 |
| PCIe replay only | +0.323 ns | +0.010 ns | 49,361 / 49,361 | 0 |

The earlier reports listed 200 camera and 375 replay CDC-15 warnings
with no critical crossings. The camera methodology report also flagged
TIMING-9, TIMING-16 and TIMING-18. Review clock exceptions, I/O delays
and automatic low tie-offs before changing the platform. These results
apply to the original SCU200 constraints and images.

## Verify your own run

Use the [notebook setup](../../../README.md#run-the-live-camera) to
start the camera. For a headless recording, select a bound device and
a new output directory. These commands run from the camera directory.
They store the native AV1 and pairing evidence, including raw hashes.
Raw frames are retained only when requested with `--save-raw`.

```bash
read -r -p "SCU200 codec device path " device
run="$(mktemp -d)/capture"
python3 -B host/live_cam3.py "$device" "$run" --frames 1800 --raw-sha256 --queue-capacity 96
python3 -B ports/su65/quality90/endurance.py "$run" --mode minute --expected-frames 1800
```

Use FFmpeg with libdav1d and the trace_headers bitstream filter.
The [offline reference](model/README.md) is optional. The audit scripts
for historical bench runs also expect their original metadata and
programming logs. There are no recordings or device images in this branch.
