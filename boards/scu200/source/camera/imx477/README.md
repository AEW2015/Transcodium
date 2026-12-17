# IMX477 to AV2 · SCU200 Rev B and SU45P

**Full-length aerial footage.** [Drone 3 hardware replay](ports/dual/playback/DRONE3.md) · [Pilot and Event reference for both codecs](ports/dual/playback/profiles/README.md) · [Watch or capture LPDDR5 flights](camera-drone-lpddr.ipynb) · [Compare Drone 2](ports/dual/playback/DRONE2.md)

**Compare both encoders on one camera.** [Record a paired 20-second MP4](camera-av1-av2-low-latency.ipynb) · [Live graphs](camera-av1-av2-live.ipynb) · [Build the SCU200 cam8 image](ports/dual/README.md) · [Bitrate variation](../../../../../docs/av-bitrate.md)

The dual SCU200 design feeds each J31 camera word to both hardware
encoders. The notebook shows synchronized decoded video, Mb/s, VMAF,
sensor fps and score lag. Use cam8 for this comparison and cam7 for
the single AV2 notebooks.

[AV2 build, setup and tests](ports/av2/README.md) · [Live video, Mb/s and VMAF](camera-av2-live-vmaf.ipynb) · [Live AV2](camera-av2-low-latency.ipynb) · [Paired AV2 and VMAF](camera-paired-su45-av2.ipynb) · [Hardware report](../../../../../docs/av2-hardware.md)

Use **cam7 layout 3** for AV2 with up to 35 luma AC coefficients. The two AV2 builds reuse the J31 receiver, ISP and
187.5 MHz camera clock. Only the SCU200 diagnostic pairs raw and coded
data. Start with the AV2 build guide above. The commands that follow
describe the retained AV1 baseline.

## IMX477 to AV1 without external memory · SU45P and SCU200 Rev B

[Live AV1](camera-av1-low-latency.ipynb) · [Paired camera and VMAF](camera-paired-su45-experiments.ipynb) · [RTL, pin interface and results](ports/su45/README.md)

Use the **SCU200 Rev B** and J31 camera to run either notebook. The
**SU45P** build is for a proposed SBVD529 board with a separate processor.
The two builds share the adaptive encoder. Each frame has one AV1 tile,
1920 × 1088 coded pixels and 1920 × 1080 visible pixels at a nominal 30 fps.

| Build from `boards/scu200/source` | Output | Verification |
|---|---|---|
| `bash camera/imx477/build-su45.sh route` | SCU200 `cam6` PCIe, paired I420 and tile | Routed and tested on SCU200 |
| `bash camera/imx477/ports/su45/build.sh route` | SU45P byte pins, encoded tile only | Routed for XCSU45P-SBVD529-2-I |

For the older paired images see the [SU65P instructions below](#reduced-su65p-profile)
or the [original two-tile branch](https://github.com/AEW2015/Transcodium/tree/scu200-imx477-q80-paired/boards/scu200/source/camera/imx477).
The `cam3` and `cam5` images use different DMA formats.

## Prepare the build

Start in `boards/scu200/source` on Linux with Bash, Python 3.11 or later
and Vivado 2026.2. The new wrappers run Vivado directly. Put `vivado` on
`PATH` or set `VIVADO_HOST_PATH` to the installation directory containing
`bin/vivado`. Configure licensing in that environment. Run the
[asset generator](ports/assets.sh) with a C11 compiler, libaom 3.8.2
and its matching static build, or reuse a verified asset directory.

```bash
export SCU200_LIBAOM_SOURCE=/path/to/libaom-3.8.2
export SCU200_LIBAOM_BUILD=/path/to/libaom-build
export SCU200_AV1_FIXED_ASSETS="$PWD/camera/imx477/build/q80-assets"
bash camera/imx477/ports/assets.sh "$SCU200_AV1_FIXED_ASSETS"
```

Choose a new directory for generation. The generator checks both assets
and prints `SU65_ASSETS_PASS`. Both builds use `generated_dct.sv` and
recreate the probability tables from `fixed-cdfs.hex`.

## Build the SCU200 measurement image

```bash
bash camera/imx477/build-su45.sh stage
bash camera/imx477/build-su45.sh wire
bash camera/imx477/build-su45.sh route
```

Each command starts a fresh build and includes the earlier steps.
`stage` runs offline. `wire` also regenerates the PCIe example and
connects the diagnostic shell. `route` implements the board. Inspect
`resources.json` in the printed `build/ports/candidate.*` directory,
then review timing, routing, CDC and methodology reports under
`work/vivado-prores.stream/codec`. Use `codec_shell.pdi` and
`codec_shell.ltx` from that same successful build. The scripts stop
before programming. The [SU45P build](ports/su45/README.md) has a
different part and pinout.

## Start J31 and open a notebook

Use the [SCU200 Linux driver](../../host) and your board's JTAG and PCIe
recovery procedure. Close camera clients and quiesce the endpoint before
reprogramming. [program.tcl](program.tcl) loads the volatile SCU200 image.
After PCIe enumeration and driver binding, check for a single
`/dev/scu200-codec-*` device. With the Vivado hardware server running,
set `SCU200_JTAG_CABLE` to the cable suffix if multiple targets are connected.

```bash
cd camera/imx477
vivado -mode batch -source host/start_sensor_jtag.tcl -tclargs startup30 /path/to/codec_shell.ltx
```

Look for `J31_ID=0x0477`, 2,333 lines, 12,000 line clocks and
`J31_STREAM_ENABLED`. Use this directory as the notebook working directory.
Install IPython, NumPy and OpenCV in the kernel and put FFmpeg with
libdav1d on `PATH`. One notebook can own the camera at a time.

* **[Low-latency stream](camera-av1-low-latency.ipynb)** runs until interrupted.
  Open `http://127.0.0.1:8766/live.ivf` or `/live.obu` on the kernel host.
  A remote viewer can forward port 8766. Set `show=False` to skip preview
  decoding. The full-resolution stream carries the FPGA output with AV1
  headers. The small JPEG preview stays in Jupyter.
* **[Paired verification](camera-paired-su45-experiments.ipynb)** saves the
  encoder input, decodes the corresponding AV1 and evaluates every visible
  frame with `vmaf` on `PATH`. The default 500 frames need about 1.57 GB
  for I420 alone. Allow 5 GB for the complete run. The optional comparison
  movie needs FFmpeg with libx264. A second, continuous decode checks the
  live VMAF scores. Results go under `build/paired-live/`.

## Check the branch without a board

From `boards/scu200/source`, run the following with the camera Python
environment and Icarus Verilog on `PATH`.

```bash
python3 -B -m unittest discover -s host/tests -p test_paired_frames.py
python3 -B -m unittest discover -s camera/imx477/host/tests
python3 -B -m unittest discover -s camera/imx477/ports/fixtures
bash camera/imx477/ports/su45/tests/run.sh
```

The [RTL tests](ports/su45/tests/README.md) include a Verilator replay.
After `build-su45.sh stage`, test the diagnostic DMA by passing the printed
candidate directory to `python3 -B camera/imx477/ports/su45/paired/test_pcie.py`.

## Reduced SU65P profile

The J31 camera delivers 1920 × 1080 at 30 fps. The FPGA captures 8-bit
I420 at 1920 × 1088 with eight padding lines. It encodes one AV1 tile per
picture at `base_q_idx = 80` with a keyframe every 30 accepted pictures.

The `cam3` image returns a native AV1 packet, the matching 3,133,440-byte
I420 input and a 64-byte CPR3 footer in one fenced PCIe completion.
The footer gives the sensor frame ID and a timestamp in 187.5 MHz ticks.
The Linux `scu200_transcode` driver presents queued results to the
[paired notebook](camera-paired-fpga-av1.ipynb).

**Target hardware is SCU200 Rev B.** SU65P sets the
[resource budget](ports/su65/README.md). Use the SCU200 image only with
the matching board. The [original two-tile example](https://github.com/AEW2015/Transcodium/tree/scu200-imx477-q80-paired/boards/scu200/source/camera/imx477)
uses `cam5` and the opposite payload order. Its `build-hq.sh` entry point remains available.

### Build

Run the following from `boards/scu200/source`. Start with the
[SCU200 build environment](../../README.md), Python 3.11 or later, Bash,
GNU patch, Vivado 2026.2, the Rev B board files and the `scu200-fpga:2026.2`
container. Set `VIVADO_HOST_PATH` to the Vivado installation directory.
Set `VIVADO_LICENSE_PATH` for a local license file or `XILINXD_LICENSE_FILE`
for a license server accessible from the container.

The [asset generator](ports/assets.sh) uses a C11 compiler and a matching
libaom 3.8.2 source and static build. It uses a synthetic input and verifies
both generated files against the encoder's pinned hashes. An instrumented
libaom archive may also require `SCU200_LIBAOM_PROBE_INCLUDE`. You can
reuse a verified `generated_dct.sv` and `fixed-cdfs.hex` pair by pointing
`SCU200_AV1_FIXED_ASSETS` at their directory and skipping generation.

```bash
export SCU200_LIBAOM_SOURCE=/path/to/libaom-3.8.2
export SCU200_LIBAOM_BUILD=/path/to/libaom-build
export SCU200_AV1_FIXED_ASSETS="$PWD/camera/imx477/build/q80-assets"
bash camera/imx477/ports/assets.sh "$SCU200_AV1_FIXED_ASSETS"
```

Use a new asset directory. A successful run prints `SU65_ASSETS_PASS`.
For an offline test, continue with **Verification** below. To build the
live camera image, run the [reduced wrapper](build-su65.sh).

```bash
bash camera/imx477/build-su65.sh wire
bash camera/imx477/build-su65.sh route
```

Each run prints a new `camera/imx477/build/ports/candidate.*` folder.
The wiring check stops at `SCU200_WIRING_PASS`. The route stage writes a
resource report, checks timing and applies the SU65P limits. Inspect
`resources.json`, `work/vivado-prores.*/codec/timing.rpt`, the route status,
CDC and methodology reports before using the result. The camera wiring
check reports BD 41-759 for unused host input and separate raw-reader
pins that Vivado ties low. Review these connections whenever changing modes.

Use `bash camera/imx477/build-su65.sh route replay` for a separate
host-fed I420 replay image. That configuration advertises `i421`,
uses four read tags and omits the camera. The paired notebook expects
the live image.

### Run the live camera

Use the SCU200 programming, PCIe recovery and driver binding procedure for
your bench. Use `codec_shell.pdi` and `codec_shell.ltx` from the same
timing-clean camera run. The build scripts stop before hardware access.
From `boards/scu200/source/camera/imx477` with a Vivado hardware server
running, set `SCU200_JTAG_CABLE` to the desired cable suffix if several
targets are attached.

```bash
vivado -mode batch -source host/start_sensor_jtag.tcl -tclargs startup30 /path/to/codec_shell.ltx
```

Check for `J31_ID=0x0477`, the readback of 2,333 lines and 12,000 line
clocks, and `J31_STREAM_ENABLED`. The original `startup` mode uses 2,334 lines.

Open [camera-paired-fpga-av1.ipynb](camera-paired-fpga-av1.ipynb) with the
camera directory as its working directory. It selects a unique
`/dev/scu200-codec-*` device. For multiple devices select the correct
path in the settings cell. Use a kernel with IPython and OpenCV, plus
FFmpeg with libdav1d. VMAF requires the `vmaf` command and can be
disabled. The default 150-frame capture retains about 470 MB of I420
when split-screen export is enabled. Set `save_split_screen = False`
to avoid retaining that reference.

### Verification

With the assets set, run these commands from `boards/scu200/source`.
The reduced test uses Icarus Verilog 12 with `iverilog` and `vvp` on
`PATH`. It stages the camera and replay sources, runs offline tests
and checks both DMA paths. No board or Vivado process is required.

```bash
python3 -B -m unittest discover -s host/tests -p test_paired_frames.py
python3 -B -m unittest discover -s camera/imx477/verify
python3 -B -m unittest discover -s camera/imx477/ports/fixtures
bash camera/imx477/ports/su65/verify.sh
```

Expect `SU65_REDUCED_PASS`. The [measured SCU200 results](ports/su65/quality90/README.md)
cover separate hardware runs. Generated projects, device images, probe
files, recordings and compiled models stay outside version control.
