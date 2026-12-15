# IMX477 paired FPGA AV1 on SCU200 Rev B · reduced SU65P profile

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

## Build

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

## Run the live camera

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

## Verification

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
