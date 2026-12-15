# IMX477 to AV2 on SCU200 Rev B and SU45P

[RTL](../../../../../../../codecs/av2/rtl) · [Design review](../../../../../../../docs/av2-review.md) · [Specification checks](../../../../../../../docs/av2-spec.md) · [Entropy tests](../../../../../../../docs/av2-entropy.md) · [AV1 comparison](../../../../../../../docs/av2-quality-replay.md) · [Live video, Mb/s and VMAF](../../camera-av2-live-vmaf.ipynb) · [Streaming notebook](../../camera-av2-low-latency.ipynb) · [Paired notebook](../../camera-paired-su45-av2.ipynb)

For simultaneous AV1 and AV2 with a common raw reference, use the
[cam8 build and notebook](../dual/README.md). The procedures here
target the single AV2 encoder.

This branch starts at AV1 commit `e234af53d5595ac177f96f388f7babcc5dda8347`.
It implements one restricted AV2 mode for 1920 × 1080 at 30 fps. The
hardware uses Q80, DC and up to 35 luma AC values per 16 × 16 block,
8 × 8 chroma DC and zero-motion prediction from a compressed key.
[Board measurements](../../../../../../../docs/av2-hardware.md) and
[matched replays](../../../../../../../docs/av2-quality-replay.md)
distinguish the tested operating point from software controls.

## Reproduce the first decoder proof

From the repository root use Linux, Git, curl, CMake, Make, Perl, a C/C++17
toolchain, Python 3.11+ with NumPy, Icarus Verilog and Verilator 5. The AVM build
downloads the official v1.0.0 tables and software, verifies their hashes
and builds the generic Release decoder. The host does no encoding on the
live path. The software model below is an offline test oracle.

```bash
set -euo pipefail
av2=codecs/av2
bash "$av2/tools/build-avm.sh"
python3 -B "$av2/tools/check_cdfs.py"
work=$(mktemp -d)
python3 -B "$av2/verify/sequence.py" --ac "$work/model"
AV2_AC=1 bash "$av2/verify/stream.sh" "$work/model/three.i420" "$work/rtl" --burst --stalls
python3 -B "$av2/verify/sequence.py" --ac "$work/check" --rtl "$work/rtl"
python3 -B "$av2/verify/sequence.py" --ac "$work/extra" --stress
AV2_AC=1 bash "$av2/verify/stream.sh" "$work/extra/three.i420" "$work/noisy" --stalls
python3 -B "$av2/verify/sequence.py" --ac "$work/checked" --stress --rtl "$work/noisy"
python3 -B "$av2/verify/test_packets.py"
python3 -B "$av2/verify/test_level.py"
python3 -B "$av2/verify/test_ac_level.py"
python3 -B "$av2/verify/test_ac_recovery.py"
python3 -B "$av2/verify/test_ac_forward.py"
python3 -B "$av2/verify/test_ac_inverse.py" --avm --rtl
```

The first three frames are gray, a bright square on gray, and gray again.
The key and two inter tiles occupy 6,070, 3,708 and 2,738 bytes. Headers
bring these to 6,102, 3,719 and 2,749 bytes. The runner compares tile
bytes and frame types, then decodes the actual packetized RTL payloads
with `avmdec --rawvideo -o decoded.i420 stream.ivf`. It checks every
visible plane against reconstructed model output and reports the first
difference. The sequence crop removes the last eight padded rows.

| Stock AVM v1.0.0 check | SHA-256 |
|---|---|
| Three-frame AV02 IVF | `3dc7e5ac0894b1bf90d987946b471f84743bedd00c848d07853b4a8940bf27d5` |
| Three visible decoded pictures | `bbed55d8c234a359ee47881a3d786ff493dd308e5cb9faace60546cafefee972` |
| Nine-frame stress IVF | `28964a0748c930d3ca099a6f15e5983ded17a70aceae7102422aa6f2a1d1c26f` |

See [AC simulation and saturation](../../../../../../../docs/av2-rtl.md) and
[entropy regressions](../../../../../../../docs/av2-entropy.md) for
forced overflow, invalid inputs, reset recovery and the AVM arithmetic
primitive tests. The model and RTL do not depend on any AV1 transform
assets.

## Build and verify both targets

Use a licensed Vivado 2026.2 installation with the SCU200 and SU45P
device files. Put `vivado` on PATH or set `VIVADO_HOST_PATH` to its
installation directory. Start at repository root. Each invocation
creates a new directory in the ignored camera build tree.

```bash
set -euo pipefail
cd boards/scu200/source/camera/imx477
candidate=$(bash ports/av2/build.sh scu200 stage | sed -n 's/^AV2_STAGE_OK //p')
python3 -B ports/av2/test_pcie.py "$candidate"
python3 -B ports/av2/verify_pair.py "$candidate" --layout 3
mkdir -p build
bash ports/av2/build.sh su45 route | tee build/av2-su45.log
bash ports/av2/build.sh scu200 route | tee build/av2-scu200.log
target=$(sed -n 's/^AV2_BUILD_PASS //p' build/av2-su45.log)
paired=$(sed -n 's/^AV2_BUILD_PASS //p' build/av2-scu200.log)
python3 -B ports/av2/check.py "$target" --paired "$paired"
for d in "$target" "$paired"; do
    (cd "$d" && sha256sum --quiet -c source.sha256 && sha256sum --quiet -c image.sha256)
done
codec="$paired/work/vivado-prores.stream/codec"
```

`stage` wires the selected design. `ip` additionally generates IP.
`route` also synthesizes, places and routes it, checks pins, clocks,
slack and resource use, and saves the PDI and probes. The stage reuses
the AV1 platform templates including some historical filenames. The
active encoder is `av2_stream` in both projects. The common staged RTL
includes eleven encoder files, demosaic, video and camera sources.
SCU200 uses its own request-driven frontend and paired adapter.
SU45P has a free-running ingress and byte pins. Review the implementation
reports, especially CDC, output delays and methodology, before deployment.
Builds never program a device.

## Streaming contract

The FPGA selects the frame type and predicts, transforms and quantizes
each block. It generates all symbols and terminates the tile. Key prediction uses the exact inverse-transform edge sums.
For inter decisions the hardware retains the key means and encoded luma
AC levels in 126 KiB of on-chip storage. A 32 KiB exception buffer
stores magnitudes above one. When full, later large key levels become
signed units in both the bitstream and the stored coefficients. The next
key normally occurs after 30 frames, extended up to 120 while each
inter tile stays at most 55% of the key size and at most 408 luma
blocks differ by six or more levels. An inter tile of 32 KiB or more
requests a new key immediately on the next picture. Aborts invalidate
the reference.

The [standalone pin contract](../su45/README.md#processor-interface)
applies through the last byte, including the inverted forwarded clock
and 14 data and status outputs. Always drain the 187.5 MHz port. Discard
an aborted tile, including its terminal beat. Resume on a valid key.
For a successful tile call [av2_packet.packet](../../host/av2_packet.py)
with `packet(tile, index, ac=True)` for level 5.1 High. Use the zero-based
picture index since the last observed key. Reset it to zero on each key
and increment it on each inter picture. Qindex 80, one SB64 tile, coded 1920 × 1088 and the
1080 crop are fixed. Buffer the length-dependent header on the processor.
Use external timing at the selected cadence. The build scripts enable
`AC=1` in both top levels. Leaving the encoder parameter at its default
or omitting the packetizer's `ac` argument selects the original DC mode.
The AC tile guard starts aborting at 389,998 accepted bytes. A downstream
stall can also cause loss if the 1,024-word FIFO fills.

The [CPR7 format](../../../../../../../docs/av2-host.md#diagnostic-wire-format)
adds the matched raw tap, timestamps and counters for measurement only.
There is no path from host pixel memory back to the encoder.

## SCU200 startup

Only the SCU200 image under `$codec` is suitable for Rev B. Keep the
last working PDI and matched probes available. Use the
[board procedure](../../README.md#start-j31-and-open-a-notebook) with
the endpoint idle and driver quiesced. On a bench with the default
hardware server and a unique cable, the volatile programming command
from the camera directory is the following.

```bash
vivado -mode batch -source program.tcl -tclargs "$codec/codec_shell.pdi" "$codec/codec_shell.ltx"
```

Check DONE and recover PCIe enumeration, BAR assignments and driver
binding according to the host's bridge topology. Confirm Gen3 ×4 and
one idle `scu200_transcode` device before starting the camera.

```bash
vivado -mode batch -source host/start_sensor_jtag.tcl -tclargs startup30 "$codec/codec_shell.ltx"
```

Use the local server and cable settings for the bench. Check the sensor
ID, frame timing and stream enable. Select the AV2 notebooks linked above.
The unchanged Linux driver transports the cam7 format. The AV2 tools
reject cam6. The [host guide](../../../../../../../docs/av2-host.md)
lists dependencies and exact replay commands.
