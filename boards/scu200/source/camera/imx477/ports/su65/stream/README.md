# Experimental single-tile AV1 stream

These sources explore how to emit a Q80 keyframe while a picture is still arriving. The encoder buffers seven strips of planar I420 in local memory. Its output is a single entropy tile with ready/valid flow control. The [host packer](host/README.md) supplies the AV1 headers and IVF framing. A receiver must discard an open tile on reset or abort.

This is a source experiment. It includes no board image, recording, sensor initialization or transport endpoint. The camera wrapper expects a 187.5 MHz encoder clock and a 200 MHz camera reference. Its input FIFO can overflow under sustained backpressure. Timing closure and live capture require separate integration and testing.

## Small offline checks

Run these from the repository root in Bash on Linux. Use Python 3.11 or later and Icarus Verilog 12 with `iverilog` and `vvp` on `PATH`. For an unpacked Debian x86-64 Icarus package, `SCU200_IVERILOG_ROOT` can point at its `usr` directory.

```bash
stream=boards/scu200/source/camera/imx477/ports/su65/stream
python3 -B "$stream/host/test_pack.py"
bash "$stream/camera/test.sh"
bash "$stream/writer/test.sh"
```

Expect five passing packer tests, `IMX477_STREAM_INGRESS_PASS` and `SU65_STREAM_WRITER_PASS`. These cover framing, source recovery and [byte carry under stalls](writer/README.md). They do not require Vivado or camera hardware.

## Stage the source tree

Use GNU `patch` and the parent project's matching `generated_dct.sv` and `fixed-cdfs.hex`. The default directory is `boards/scu200/source/work/av1-full-picture/xsim`. Set `SCU200_AV1_FIXED_ASSETS` to another directory containing both files if needed. The output directory must be new.

```bash
work=$(mktemp -d)
stage="$work/stream"
python3 -B "$stream/stage.py" "$stage"
(cd "$stage" && sha256sum -c source.sha256)
bash "$stream/writer/test.sh" "$stage/rtl/entropy_step.sv"
```

Staging uses the parent `quality90g30` preparation step for the shared arithmetic and camera dependencies. It selects a dedicated intra-only worker and writer here. Staging generates sources only.

## Optional experiments

- The [pattern regression](pattern/README.md) and `bash "$stream/replay.sh" "$stage" "$input" 2` require Verilator, Make, C/C++ compilers, the libaom source and build described in that link, and FFmpeg with libdav1d. Set `input` to a file containing at least two 1920×1088 I420 frames with 1080 visible lines and neutral padding. The pattern test models the camera IP and clocks.
- `bash "$stream/ooc.sh" "$stage"` runs out-of-context encoder implementation in a new work directory. Supply a licensed Vivado installation with device support on `PATH` or set `VIVADO` to its executable. The separate staged `camera/elaborate.tcl` checks the camera IP and wrapper in an empty Vivado workspace. Neither check establishes board-level timing.
- The recording analyses require your own `reference.i420` and `camera-fpga-av1.ivf` in one directory. `measure/bitrate.py RECORDING REPORT` checks a G30 result JSON with `result.frames`, `result.reference_sha256` and `result.cadence.ivf_sha256`. `compare/mjpeg.py RECORDING` also needs `manifest.json`, 30 consecutive frames, FFmpeg with MJPEG and the VMAF CLI. Both Python scripts use the quality90 reference model.
