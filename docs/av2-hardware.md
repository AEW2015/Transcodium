# AV2 AC implementation and J31 measurements

[Build and run](../boards/scu200/source/camera/imx477/ports/av2/README.md) · [Software and matched comparisons](av2-quality-replay.md) · [RTL verification](av2-rtl.md) · [Host and archived layout 2](av2-host.md)

## Vivado 2026.2 routed results

The standalone and diagnostic designs share [19 byte-identical RTL
files](../boards/scu200/source/camera/imx477/ports/av2/shared.json).
Both use the same luma AC profile at 187.5 MHz with no UltraRAM,
external frame memory or LPDDR interface. Vivado 2026.2 build 6713330
generated both PDIs. Only the diagnostic design includes PCIe and raw DMA.

| Routed design | LUT | FF | BRAM36 | DSP | Setup / hold slack in ns |
|---|---:|---:|---:|---:|---:|
| [SU45P AV2](../boards/scu200/source/camera/imx477/ports/av2/su45-resources.json) | 8,333 | 8,750 | 64 | 50 | +0.706 / +0.014 |
| [SU45P AV1](../boards/scu200/source/camera/imx477/ports/su45/README.md#implementation-and-hardware-measurements) | 17,049 | 17,313 | 56.5 | 79 | +0.668 / +0.010 |
| SU45P capacity | 24,000 | 48,000 | 72 | 96 | |
| [SCU200 AV2 diagnostic](../boards/scu200/source/camera/imx477/ports/av2/scu200-resources.json) | 12,752 | 17,742 | 86 | 50 | +1.126 / +0.010 |
| SCU200 AV1 diagnostic | 21,504 | 26,396 | 78.5 | 81 | +0.718 / +0.010 |

**XCSU45P-SBVD529-2-I** uses 34.72% of LUTs, 18.23% of FFs, 88.89%
of block RAM and 52.08% of DSPs. Eight BRAM36s remain. Of 64 used, the
camera takes five, strips take 30 and the reference store takes 29.
The encoder alone uses 4,223 LUTs, 4,641 FFs, 59 BRAM36s and 50 DSPs.
Of those DSPs, 34 implement the forward transform, 14 implement
prediction including the inverse, and two implement entropy coding.
The [staged manifest](../boards/scu200/source/camera/imx477/ports/av2/su45-source.sha256)
includes the processor header template. The standalone byte outputs
meet +1.294 ns setup and +0.838 ns hold under the proposed pinout and
0.5 ns receiver setup and hold plus 0.1 ns relative board skew.
Physical SU45P testing, electrical validation and a processor capable
of draining bursts at 187.5 MB/s remain open.

**XCSU200P-SBVA1024-2-E** uses 12.77% of LUTs, 8.89% of FFs, 44.79%
of BRAM and 13.02% of DSPs for the full paired diagnostic. The encoder
itself uses 4,218 LUTs, 4,424 FFs, 59 BRAM36s and 50 DSPs. The
[manifest](../boards/scu200/source/camera/imx477/ports/av2/scu200-source.sha256)
also records the generated PCIe connections.

### Timing review

Both implementations have zero routing errors, unclocked register
pins or unconstrained internal endpoints, and pass bus-skew checks.
The final timing reports show no failing setup or hold endpoints.
Warnings remain for clock-enable crossings (CDC-15, 40 on SU45P
and 179 on SCU200), external I/O delays (TIMING-18, 14 and 15),
RAM mapping, DSP pipelining and resets. SCU200 also has one TIMING-9.
Review them before changing the board, interface or clock configuration.

The SCU200 methodology check reported 19 TIMING-16 warnings between
PCIe CORECLK and user logic (−1.205 to −1.016 ns). The final timing
summary for this clock pair has zero failing endpoints out of 3,269.
Reopening the routed checkpoint and querying every listed endpoint
from the launch clock returned at least +2.795 ns setup and +1.577 ns
hold. The checker preserves the original warnings. Repeat it with
`codec` set as in the build guide from the camera directory.

```bash
vivado -mode batch -source ports/av2/check_bar.tcl -tclargs \
  "$codec/project/endpoints.runs/impl_1/xilinx_pcie4_uscale_ep_routed.dcp"
```

## Physical SCU200 Rev B

The volatile cam7 layout 3 PDI has SHA-256
`fd300c4669b75f3706136c34995edfbbef980abe6767c71f656b399476db4468`.
JTAG reported DONE, the PCIe endpoint returned at 8.0 GT/s ×4 with the
existing `scu200_transcode` driver, and J31 read back IMX477 ID 0x0477.
The previous cam6 and cam7 images and matching probes remain available
locally for rollback.

### Quality on the physical camera

The [measurement record](../boards/scu200/source/camera/imx477/verify/av2-quality-hardware.json)
includes camera IDs, PDI and input hashes, the decoder hash, lengths,
key positions, latency distributions and both quality scores. A first
key and two inter pictures (IDs 50–52) matched the model and stock
AVM v1.0.0. The following four separate takes used the FPGA for all AV2
coding. Every one of the 1,070 native packets matched the offline
encoder model. Continuous stock AVM decoding of each clip agreed on
every visible sample. All runs measured **30.004 fps with zero missing
sensor IDs**. The sensor has 2,333 lines at 12,000 clocks per line.

AV1 is a calibrated adaptive model replay on each take's exact input.
It previously reproduced all 500 original chart packets from the AV1
board. Both padded and cropped input hashes must match. The original
AV1 hardware take at 2.739 Mb/s and 93.448 VMAF is a separate
[matched replay](av2-quality-replay.md). Native Mb/s below includes
headers at nominal 30 fps and excludes IVF, transport and raw DMA.
Scores use the visible 1920 × 1080 BT.709 limited 8-bit I420 crop with
VMAF v0.6.1. P5 is the nearest-rank fifth percentile.

| Input | Frames | AV2 Mb/s | AV2 mean | AV2 P5 | AV2 minimum | AV1 Mb/s | AV1 mean | AV1 P5 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Static chart | 500 | 0.827 | 95.277 | 94.991 | 94.767 | 2.726 | 93.383 | 93.273 |
| Short exposure, high gain | 90 | 0.801 | 91.941 | 91.652 | 91.548 | 2.166 | 91.185 | 91.036 |
| Exposure step and return | 240 | 0.969 | 94.266 | 92.289 | 88.271 | 2.583 | 92.554 | 91.277 |
| Color bars and return | 240 | 1.001 | 95.167 | 95.014 | 89.533 | 2.041 | 93.361 | 93.273 |

| Input | AV2 keys | Largest native packet in bytes | Fewer AV2 bytes | AV2 NEG | AV1 NEG |
|---|---:|---:|---:|---:|---:|
| Static chart | 5 | 72,572 | 69.66% | 91.273 | 91.895 |
| Short exposure, high gain | 1 | 55,691 | 63.02% | 89.252 | 89.621 |
| Exposure step and return | 3 | 72,796 | 62.50% | 90.493 | 90.996 |
| Color bars and return | 3 | 98,789 | 50.98% | 91.642 | 91.834 |

**All four means exceeded 90.** The chosen setting enhances stronger
AC coefficients. The gain over AV1 on the standard metric reverses
under the enhancement-discounted NEG model. The byte reductions are
direct comparisons at the settings tested. They are not BD-rate
estimates. Motion is represented by a separate 500-picture archived
IMX477 clip. There, AV2 RTL used 5.770 Mb/s at 96.421 against AV1
hardware at 5.620 Mb/s and 96.867. The chart win does not extend to
that clip.

Startup used 2,000 exposure lines, gain code 928 and unity digital gain.
The high-gain setting used 600 lines and gain 970. It approximates
low light without controlling ambient illumination. The exposure
step read back both settings and the color-bars test confirmed pattern
disable on return. These controlled sensor transitions test the refresh mechanism under
repeatable changes. Natural cuts could produce different results.

### Two transient scores below 90

In each 240-frame take one picture missed 90. The return from high gain
scored 88.271 at index 190 and the return from bars scored 89.533 at
index 136. Each large inter triggered a key on the next frame, scoring
97.818 and 97.759 respectively. A causal refresh rule cannot retroactively
change the first frame of a cut.

A [software sensitivity test](../boards/scu200/source/camera/imx477/verify/av2_transition_quality.py)
re-encoded those two inter pictures with their original keys, verified
the changed packets with stock AVM and scored the central picture with
its original temporal neighbors. Suppressing AC differences of at most
two instead of three gave **91.302** at 63,561 bytes instead of 60,479
on the exposure return and **92.550** at 103,343 bytes instead of
98,789 on the bars return. This uses hindsight to select the two
pictures. No automatic transition detector was routed or tested.
The published board results above use threshold three throughout.

### Streaming and latency

The [live notebook](../boards/scu200/source/camera/imx477/camera-av2-low-latency.ipynb)
streamed 1,800 frames through its local IVF server. The client received
5,995,517 native bytes, 15 keys, 0.799 Mb/s and 30.0042 sensor fps.
There were no missing IDs or skipped previews. Jupyter received 1,800
preview submissions at 30.027 fps over its measured interval. An
independent continuous AVM decode returned 5,598,720,000 visible bytes.
The [paired notebook](../boards/scu200/source/camera/imx477/camera-paired-su45-av2.ipynb)
also replayed the 500-frame capture, reproduced all decoded bytes
and per-frame scores and displayed the lowest-scoring frame, ID 284.

| Live notebook, 1,800 frames | Median ms | p95 ms | Maximum ms |
|---|---:|---:|---:|
| First planar word to first entropy byte | 0.22889 | 0.22890 | 0.22924 |
| First planar word to last entropy byte | 15.75997 | 15.75997 | 16.09011 |
| Host DMA completion to native packet | 0.257 | 0.536 | 1.536 |
| Host DMA completion to preview submission | 29.874 | 40.394 | 197.253 |

The first two intervals use the FPGA clock. The last two start when
the host receives the DMA completion. Packetization requires the
successful final length. The paired 500-frame recorder also extracts
the raw pixels, so its DMA-to-packet median was 7.121 ms. The live
path skips this work. The measurements exclude exposure, some
transport time and physical display scanout. End-to-end latency was
not measured.

See the [host instructions](av2-host.md#live-scu200-diagnostic) for
calibration, packet checks, scoring and the explicit mean VMAF test.
The exact sensor recordings remain outside version control.
The prior DC-only results are preserved in the
[layout 2 record](av2-host.md#archived-layout-2-on-scu200-rev-b)
and commit `4f34f55`.

## Repeat a controlled transition

After [startup30](../boards/scu200/source/camera/imx477/ports/av2/README.md#scu200-startup)
use one camera client. The commands below run from the camera directory
with the same `codec` variable and a Python environment as in the
[host guide](av2-host.md). Use a fresh output directory per run.
Set `test=av2-cut` to test sensor-generated bars and a return to the scene.
These operations temporarily change the sensor, then restore the
startup values in a Tcl cleanup handler. Keep the JTAG session running
until readback completes. The captured index of each step can vary.

```bash
set -euo pipefail
test=av2-exposure
run=$(mktemp -d "$PWD/build/transition.XXXXXXXX")
export PYTHONPATH="$PWD/host" PDI="$codec/codec_shell.pdi" recording="$run/pairs"
vivado -mode batch -notrace -nojournal -log "$run/sensor.log" \
  -source host/start_sensor_jtag.tcl -tclargs "$test" "$codec/codec_shell.ltx" >"$run/sensor.out" 2>&1 &
control=$!
until grep -qs '^J31_GROUP_START' "$run/sensor.out"; do
    kill -0 "$control" || { cat "$run/sensor.out"; exit 1; }
    sleep 0.1
done
ok=0
python3 -B -c 'from av2_benchmark import record
import os, sys
print(record(os.environ["recording"], sys.argv[1], frames=240, image=os.environ["PDI"]))' "$test" || ok=$?
wait "$control"
grep '^J31_' "$run/sensor.out"
(( ok == 0 ))
python3 -B -c 'from av2_benchmark import score
import os
print(score(os.environ["recording"]))'
python3 -B verify/av2_check_capture.py "$recording"
```

To rerun the offline sensitivity test on either recorded return, use
`python3 -B verify/av2_transition_quality.py "$recording"` after scoring.
It requires an interior inter frame as the worst-scoring picture.
