# SU45P encoder regression

Run these commands from `boards/scu200/source/camera/imx477`. All inputs
are synthetic. Both scripts use temporary directories and run without an
FPGA, camera, PCIe driver or Vivado installation.

## Control and storage

Use Bash, Python 3.11 or newer and Icarus Verilog 12 with `iverilog` and
`vvp` on `PATH`. For an unpacked Debian x86-64 Icarus installation, set
`SCU200_IVERILOG_ROOT` to its `usr` directory. The default checks use the
[encoder RTL](../rtl) and [camera ingress](../camera/rtl) directly. They
need no generated Q80 assets.

```bash
bash ports/su45/tests/run.sh
```

Expect `SU45_TESTS_PASS`. Icarus may report that constant selects in
`always_*` include all bits in the sensitivity list.

- The packet tests exercise key and fixed-reference inter headers, explicit
  key lists, size boundaries, aborted writes and malformed arguments.
- The policy test makes 227 checks including signed residual thresholds,
  408 versus 409 changed blocks, the 55% size comparison, transfer gaps,
  30 and 120 picture intervals, and the 32 KiB refresh trigger.
- The Python model classifies 2,044 luma blocks independently of the RTL.
  The test compares each cycle including invalid rows, resets, back-to-back
  blocks and the seven-cycle delay after the final accepted row.
- The reference test fills the 88 KiB limit exactly. It compares all 40,050
  physical 18-bit words with a separate bit packer, including a final
  literal across the last two words. It checks all 1,024 signed levels,
  two full reads of 8,160 records, stalls, rewind and reset. A 64-bit
  instance tests overflow rejection and recovery.
- The [ingress test](../../su65/stream/camera/ingress_tb.sv) exercises the
  SU45P planar converter and FIFO with four valid and five rejected inputs.

Add `--strip` to run a full-size randomized strip memory test after the
default checks. Set `STRIP_SEED` to change its seed.

```bash
STRIP_SEED=454771 bash ports/su45/tests/run.sh --strip
```

The first picture forces stalls at all 480 column reuse boundaries.
The second rotates plane order and inserts random gaps after a reset.
Each picture compares 130,560 luma row vectors and 16,320 rounded chroma
means against a full I420 array held only by the testbench.

## Three-picture AV1 stream

This separate test needs the two Q80 files from the
[asset generator](../../assets.sh), Verilator 5.020, a C++17 compiler,
GNU Make and FFmpeg with libdav1d. An unpacked Verilator installation
without Make can use `VERILATOR_ROOT` and `CXX` to compile directly.

```bash
export SCU200_AV1_FIXED_ASSETS="$PWD/build/q80-assets"
bash ports/su45/tests/stream.sh
```

The driver substitutes a synthetic YUYV source at the ISP output and
feeds 1,080 active lines at 2,679 clocks per line, with 6,250,000 clocks
between frame starts. It checks the first tile byte arrives during capture,
forces stalls on the encoder's internal byte interface, and verifies
metadata, frame boundaries and key flags. The camera top ties ready high.

A 128 × 128 bright square appears only in the middle picture. This gives
one key and two inter pictures, with changed-block counts of 0, 64 and 0.
The [packer](../host/pack.py) wraps the three tiles using those key flags.
FFmpeg decodes the IVF with libdav1d and the test compares every decoded
I420 byte, including the eight padding lines, with the expected pattern.
These constant regions decode exactly at Q80. General camera footage is
lossy. Expect `SU45_STREAM_PASS`.
