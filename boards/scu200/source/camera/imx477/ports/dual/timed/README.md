# Timed cam8 input FIFO test

Run these commands from `boards/scu200/source/camera/imx477` with Python
3.11+, Verilator 5, a C++ compiler and the [cam8 assets](../README.md#build-and-program).
The test only needs the staged source tree. It never opens a camera or PCIe
device. A simulator build and the resulting CPR8 files live in a temporary
directory.

## Public regression

The included generator makes a two-picture cut from a patterned field to
eight color bars. The 1,024-word queue raised `request_error` on line 113
of the second picture. The staged 32,768-word queue peaked at 1,918
words on line 117 and returned both raw pictures intact.

```bash
set -euo pipefail
mkdir -p build
stage=$(bash ports/av2/build.sh dual stage | sed -n 's/^AV2_STAGE_OK //p')
work=$(mktemp -d "$PWD/build/timed.XXXXXXXX")
python3 -B ports/dual/timed/bars.py "$work/public.i420"
test_cam8=(python3 -B ports/dual/timed/check.py "$stage"
           --source "$work/public.i420" --frames 0 1 --burst)
"${test_cam8[@]}" --depth 1024 --expect-overflow
"${test_cam8[@]}"
```

A negative test succeeds only if an input arrives at a full FIFO and the
real request controller raises `request_error` on that edge of the last
selected frame. An earlier fault, encoder error or missed deadline fails.

## Local recordings

Use `--source` with any concatenated 1920 × 1088 I420 recording. Each
3,133,440-byte frame includes the eight neutral Y rows and four neutral
rows on each chroma plane. Frame indices start at zero. The replay resets
once, before the first selected picture. For an exact packet comparison,
start at a common key, include all later keys and preserve both reference
histories. The sparse example skips steady inter pictures that leave the
key references unchanged. To compare AV2 with the full recording, the
checker reinstates each selected picture's original order hint before
comparing the entire native packet. Both optional references use 30/1 IVF
with the original frame count. Omit either reference if unavailable.

The local `ac-bars` example uses the layout 3 cam7 capture of sensor IDs
4805–5044. Camera media are excluded from git. To make an alternative,
use the [cam7 paired capture](../../av2/README.md) and optionally the
[adaptive AV1 replay](../../../../../../../../docs/av2-av1-sweep.md).
Update the indices to match the take. The original recording has
`reference.i420` SHA-256
`cbd6e76dac4409e1b336f9c1e72a471ec079641594c94379c2db1d80b3a0fc64`.

```bash
bars=build/paired-av2/ac-bars
replay=(python3 -B ports/dual/timed/check.py "$stage"
        --source "$bars/reference.i420"
        --av1 "$bars/adaptive-av1/combined/output.ivf" --av2 "$bars/av2.ivf")
"${replay[@]}" --frames 0 62 63 136 137
"${replay[@]}" --frames 0 62 63 136 137 --burst --service 6
"${replay[@]}" --frames 0 62 --burst --depth 1024 --expect-overflow
"${replay[@]}" --frames 63 136 --burst --depth 1024 --expect-overflow
"${replay[@]}" --frames 0 62 --burst --depth 16384 --expect-overflow
```

## RTL simulation results

Each input word represents Y0, Cb, Y1 and Cr plus two sideband bits in the
34-bit FIFO. The test clocks the staged request controller, planar converter,
both encoders and CPR8 adapter at 187.5 MHz. The stimulus reconstructs
post-ISP words from I420 by repeating each chroma row twice. Each line
occupies 12,000 sensor clocks at 840 MHz, with 2,333 lines per frame.
The driver preserves fractional line phase and skips idle blanking after
the complete result. `--burst` supplies the 960 words per active line in
consecutive clocks. The default sends one every two clocks. `--service 6`
accepts one eight-byte output transfer every six codec clocks.

| Input frame | Default peak words | Burst peak words with service 6 |
|---|---:|---:|
| 0, chart key | 2 | 480 |
| 62, switch to bars | 20,705 | 21,118 |
| 63, bars key | 2 | 480 |
| 136, return to chart | 6,046 | 6,460 |
| 137, chart key | 2 | 480 |

All five raw pictures and both sets of five native packets matched the
original input, adaptive AV1 model and cam7 hardware AV2 references.
The highest occupancy occurred on line 979. AV1 backpressure stalled
the common pixel input while AV2 remained ready. The longest burst run
completed at cycle 3,143,190 of 6,249,108. With always-ready output the
1,024-word queue failed at lines 557 and 623 on the two transitions.
A 16,384-word queue also failed on the switch to bars, at line 887.

These measurements bound the tested traces. They cannot guarantee that
an arbitrary source or longer DMA pause will fit. The first-word
fall-through FIFO is a behavioral model with immediate data visibility
after a write. It omits vendor reset and read pipelines. The test models
post-ISP word timing and output service directly. Physical CSI, PCIe,
clock crossings and host scheduling need separate verification.
