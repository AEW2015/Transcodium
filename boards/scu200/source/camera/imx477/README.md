# IMX477 paired FPGA AV1 on SCU200 Rev B

The J31 IMX477 sends 1920 × 1080 video at nominal 30 fps. The FPGA uses
8-bit I420 at 1920 × 1088 with eight padding lines and emits native AV1
with `base_q_idx = 80`. An independent LPDDR burst reader transfers the
same I420 frame over PCIe while encoding proceeds.

The `cam5` image publishes one fenced host result containing I420, then
AV1, then a versioned 64-byte CPR5 footer. The footer carries the sensor
frame ID and capture timestamp from a 187.5 MHz clock. The stock
`scu200_transcode` driver exposes the queued results. The paired notebook
decodes the AV1 and compares it with the matching encoder input.

## Build

From `boards/scu200/source`, use the repository's [SCU200 build environment](../../README.md)
with Vivado 2026.2, the Rev B board files, and the `scu200-fpga:2026.2`
container. Set `VIVADO_HOST_PATH` and the license through `VIVADO_LICENSE_PATH`
or `XILINXD_LICENSE_FILE`. Set `SCU200_AV1_FIXED_ASSETS` to the directory
containing `generated_dct.sv` and `fixed-cdfs.hex` from the full-picture run
of `tests/run_av1_fixed_picture.sh`. Its simulator may place these files in
the `xsim` subdirectory.

```sh
bash camera/imx477/build-hq.sh wire
bash camera/imx477/build-hq.sh route
```

The wrapper defaults to Q80 and PCIe Gen3 ×4. Check the generated
`codec/timing.rpt` and `codec/route_status.rpt` before loading
`codec/codec_shell.pdi` and its matching probes. Use the existing PCIe
recovery and driver-binding procedure for your bench.

From the `camera/imx477` directory on the host, run the camera startup Tcl
with the matching probes. Use the Vivado hardware server for your JTAG cable.
Set `SCU200_JTAG_CABLE` to a cable suffix if multiple targets are connected.

```sh
vivado -mode batch -source host/start_sensor_jtag.tcl -tclargs startup /path/to/codec_shell.ltx
```

Open `camera-paired-fpga-av1.ipynb` with the camera directory as the notebook
working directory. The kernel needs IPython, OpenCV, and FFmpeg with libdav1d.
The container supplies FFmpeg when a local executable is unavailable. VMAF
requires the `vmaf` command and can be switched off in the notebook.

## Verification

```sh
python3 -m unittest discover -s host/tests -p test_paired_frames.py
python3 -m unittest discover -s camera/imx477/verify
bash camera/imx477/verify/overlap/run.sh
```

The original routed Geto image used 83,882 of 99,840 LUTs and closed at
+0.173 ns setup and +0.010 ns hold slack. In a 20-minute capture it returned
36,121 consecutive 1080p pairs at 29.99 fps, averaging 93.98 MB/s I420 and
3.44 MB/s native AV1. All 36,121 AV1 pictures decoded after capture. Separate
hardware counters for DMA drops and FIFO overflows were unavailable.

The 120-frame chart clip averaged 92.91 VMAF. Its native Q80 packets matched
an FPGA replay of the same I420 bytes after reset. The branch contains the
source, build flow, and notebook. Generated projects, bitstreams, and
recordings are local build outputs.
