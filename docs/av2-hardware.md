# J31 AV2 implementation and board measurements

[Reproduce the builds](../boards/scu200/source/camera/imx477/ports/av2/README.md) · [Paired replays](av2-host.md) · [Matched-rate sweep](av2-av1-sweep.md) · [Spatial limitation](av2-spec.md#spatial-experiment)

## Routed in Vivado 2026.2

Both FPGA projects completed routing and generated PDIs in Vivado
2026.2 build 6713330. All numbers below include the camera and ISP.
Only the SCU200 rows include PCIe and the paired diagnostic. All designs
use a 187.5 MHz codec clock, no LPDDR and zero UltraRAM.

| Implementation | LUT | FF | BRAM36 equivalent | DSP | Setup / hold slack (ns) |
|---|---:|---:|---:|---:|---:|
| SU45P AV2 | 4,999 | 4,826 | 12.5 | 5 | +1.294 / +0.015 |
| SU45P AV1 baseline | 17,049 | 17,313 | 56.5 | 79 | +0.668 / +0.010 |
| SU45P capacity | 24,000 | 48,000 | 72 | 96 | |
| SCU200 AV2 diagnostic | 9,494 | 14,030 | 34.5 | 5 | +1.309 / +0.010 |
| SCU200 AV1 diagnostic | 21,504 | 26,396 | 78.5 | 81 | +0.718 / +0.010 |

On XCSU45P-SBVD529-2-I this occupies 20.83% of LUTs, 10.05% of
flip-flops, 17.36% of block RAM and 5.21% of DSPs. It leaves 19,001
LUTs, 43,174 FFs, 59.5 BRAM36s and 91 DSPs. The standalone AV2 encoder
itself uses 1,266 LUTs, 717 FFs, 7.5 BRAM36s and 5 DSPs. Of that
memory, the strip reducer uses two blocks and the predictor uses 5.5.
The camera uses another five. The SCU200 PCIe IP accounts for 22 more.
These small figures are specific to the DC-only subset. They cannot
predict a quality-competitive design's final fit.

[SU45P resources and hashes](../boards/scu200/source/camera/imx477/ports/av2/su45-resources.json) · [SCU200 resources and hashes](../boards/scu200/source/camera/imx477/ports/av2/scu200-resources.json) · [Shared RTL](../boards/scu200/source/camera/imx477/ports/av2/shared.json) · [AV1 reference](../boards/scu200/source/camera/imx477/ports/su45/README.md#implementation-and-hardware-measurements)

Both routes have zero routing errors, no unclocked register pins,
zero unconstrained internal endpoints, and passing bus-skew checks.
The [SU45P](../boards/scu200/source/camera/imx477/ports/av2/su45-source.sha256)
and [SCU200](../boards/scu200/source/camera/imx477/ports/av2/scu200-source.sha256)
manifests cover the staged sources. Both contain an earlier host packet
template. The processor-side tier bit was changed to 4.0 High after
staging. The active host file has SHA-256
`e5968c0af4b878dcccfbc9fa41e0e68ad1e9de5f41dafc46f4103100b0979dcc`.
The template is never synthesized. The five RTL sources in both routed
projects match the tested tree byte for byte.

### Timing caveats

* The SU45P byte outputs meet +1.294 ns setup and +0.838 ns hold
  with assumed receiver setup and hold of 0.50 ns each and at most
  0.10 ns relative board skew. The board and pinout are proposed.
  Physical SU45P testing, electrical validation and a receiver that
  sustains 187.5 MB/s bursts remain open.
* The detailed CDC reports show only CDC-15 warnings, 40 on SU45P
  and 179 on SCU200. They include 36 CSI packet FIFO paths and four
  debug paths in each design. SCU200 adds 72 PCIe paths and 67 clock
  bridge paths. The methodology reports retain 14 and 15 TIMING-18
  warnings for external I/O respectively, plus reset and RAM mapping
  warnings. SCU200 also reports one TIMING-9. Review these on any new
  board or clock configuration. No warnings were suppressed to get a pass.
* SCU200 methodology flagged four TIMING-16 warnings at −1.008 ns
  from PCIe CORECLK to the BAR submission queue. Reopening the completed
  checkpoint and querying each named path returned +2.992 ns setup
  and +1.630 ns hold for each one. The corresponding clock pair has
  zero failing endpoints out of 3,269 in the final timing summary.
  The separate [checkpoint check](../boards/scu200/source/camera/imx477/ports/av2/check_bar.tcl)
  can be repeated from the camera directory with the build guide's
  `codec` variable.

```bash
vivado -mode batch -source ports/av2/check_bar.tcl -tclargs \
  "$codec/project/endpoints.runs/impl_1/xilinx_pcie4_uscale_ep_routed.dcp"
```

## Physical SCU200 Rev B

A volatile JTAG load on XCSU200P-SBVA1024-2-E reported DONE. The
programmed cam7 PDI SHA-256 was
`1567578b0de2c8e4dc9118d0a55931e94c8b17b038901597ca4841532896a263`.
The matched LTX hash was
`a359c538e9309383a8f60f57c59dee0c40a095dbd43cc5f87da410988eb2088c`.
The board reconnected at 8.0 GT/s ×4 with the existing
`scu200_transcode` driver. J31 read back sensor ID 0x0477,
2,333 lines and 12,000 line clocks. Startup used exposure 2,000,
analog gain code 928 and digital gain 0x0100. The previous cam6
PDI and probes were checked and retained for rollback.

1. Live sensor IDs 42–44 produced a key and two inter pictures.
   The native packets matched the model. Stock AVM reconstructed all
   samples with visible SHA-256
   `33db4a7c58f0b8b221bfc66ae735898fd24aa4b863838d39813d9f7ce38d5ac5`.
2. The next **500 consecutive frames** had no gaps at 30.00421 fps.
   AV2 used 1,496,607 native bytes, 0.71837 Mb/s at nominal 30 fps,
   with five keys. VMAF was 6.697 mean and 6.269 fifth percentile.
   The calibrated adaptive AV1 model scored 93.465 on exactly that
   input at 2.76025 Mb/s. See the [full camera report](av2-host.md)
   and [machine-readable results](../boards/scu200/source/camera/imx477/verify/av2-results.json).
3. A 90-frame high-gain test passed. A separate attempt to restore the
   exposure during capture via a second hardware-manager connection
   stopped after 264 frames with a driver I/O error. No missing-frame
   count can be inferred from that take. The previous exposure was
   verified after the error. The failure was excluded from VMAF.
4. The live notebook then delivered **1,800 consecutive pictures** to
   a loopback IVF reader and submitted 1,800 AVM previews. A second AVM
   decode produced 5,598,720,000 visible bytes. The stream carried
   5,329,492 native bytes, 15 keys and a 27,151-byte peak. Sensor
   cadence was 30.00421 fps. Preview submission averaged 30.008 fps.
5. A single-session repeat recorded both exposure steps without a gap.
   Another run switched between the scene and sensor-generated color
   bars. Both runs lasted 240 pictures. All 1,070 pictures across the
   four scored takes matched the reference decoder and model. The
   repeated test does not establish the cause of the earlier error.
   The measured take with motion is an offline replay of an earlier
   real camera recording. Short exposure with high gain approximates
   dim imagery. Ambient illuminance was not measured.

| Live notebook timing, 1,800 frames | Median ms | p95 ms | Maximum ms |
|---|---:|---:|---:|
| First accepted planar word to first entropy byte | 0.22778 | 0.22779 | 0.22779 |
| First accepted planar word to final entropy byte | 15.54325 | 15.54325 | 15.68822 |
| Completed host DMA to native packet ready | 0.241 | 0.358 | 3.055 |
| Completed host DMA to Jupyter preview submission | 29.287 | 34.648 | 140.394 |

The counters begin after sensor exposure and ISP processing have
started. A complete packet requires a successful final byte and host
headers. DMA completion comes from a different clock domain and the
host timestamps begin after the driver returns. Adding the rows would
omit unmeasured transport intervals and double-count other work.
No photon-to-screen latency was measured.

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
