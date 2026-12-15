# AC encoder verification

[Architecture and prior work](av2-review.md) · [Build and first decode](../boards/scu200/source/camera/imx477/ports/av2/README.md) · [Scoring](av2-quality-replay.md) · [Hardware](av2-hardware.md)

## What is simulated

Each test uses the FPGA encoder with `AC=1` and a host packetizer that
adds headers after the tile terminates. AVM v1.0.0 verifies the decoded
visible samples independently. The [forward transform](av2-forward.md),
[inverse and level checks](av2-quality-replay.md#validation) and
[entropy unit](av2-entropy.md) have additional unit tests.

The first test emits a key and two inter pictures. The larger direct
test includes random block means, full-band noise and scene changes.
It feeds a pausable planar source as fast as the RTL accepts input.
All nine packets and reconstructions matched, including the 178,585-byte
random-noise key. This verifies coding under backpressure. An actual
camera cannot wait indefinitely for the encoder.

The timed simulation includes the post-ISP FIFO and converts YUYV to
planar I420 in the same order as the camera. It sends one pixel pair
every two cycles during active lines. The burst variant sends a pair
every cycle. Both use 2,333 lines of 12,000 sensor clocks at 840 MHz.
At 187.5 MHz that gives 6,249,107 or 6,249,108 cycles per frame.
A 64-line band has only about 171,429 cycles for 480 blocks, or 357
cycles per block averaged within that band. Full-frame throughput
alone can miss an overflow. The stalled receiver inserts seeded
random stalls plus 64 consecutive clocks of backpressure every 8,192
cycles.

## Failure and recovery

`python3 -B codecs/av2/verify/test_ac_recovery.py` builds the timed
simulation and checks forced faults, reset and FIFO overflow against a
neutral recovery key. The same test sends a full-band random key from
the stress sequence with neutral padding. With no receiver stalls the
timed camera filled all 1,024 FIFO words and terminated the failed
picture at cycle 201,028. The burst simulation with receiver stalls
terminated it at cycle 200,963. In each case the invalid partial tile
was discarded and the next frame produced a byte-identical fresh key.
The test explicitly expects the failure, without forcing the stall
in either random-key trial. Real-time operation is content dependent.
A separate tile-length guard also aborts oversized pictures.

## Replay the same J31 recordings

Run the [model replay](av2-quality-replay.md#reproduce) first. The
following assumes its output is under `build/ac-quality` in the camera
directory. Start from the repository root. Point `TMPDIR` to a filesystem
with space for the input and decoded frames.

```bash
set -euo pipefail
verify="$PWD/codecs/av2/verify"
base="$PWD/boards/scu200/source/camera/imx477/build/ac-quality"
work=$(mktemp -d)
python3 -B "$verify/sequence.py" "$work/proof" --ac
for mode in planar sensor; do
    flags=()
    if [[ $mode == sensor ]]; then flags+=(--timed); fi
    simulator="$work/$mode"
    AV2_AC=1 AV2_SIMULATOR="$simulator" bash "$verify/stream.sh" \
        "$work/proof/three.i420" "$work/proof-$mode" --stalls "${flags[@]}"
    for scene in chart motion high_gain cut; do
        python3 -B "$verify/replay_tiles.py" "$simulator" "$base/$scene/l25-d3-b32" \
            "$work/$mode-$scene" --jobs 4 "${flags[@]}"
    done
done
```

The [replay checker](../codecs/av2/verify/replay_tiles.py) splits at
model key indices for parallel simulation. It includes the next key in
the preceding group to check autonomous refresh before resetting for
random access. Each unique output contributes once to the assembled
stream. The checks compare every tile, type, length and native stream
digest, continuously decode each assembled IVF and verify the SHA-256
of all visible I420 samples against the model run. This is a post-ISP
test. The CSI-2 receiver, PCIe host and continuous camera capture are
covered separately on the board.

## Measured simulation results

Both the direct and timed simulations matched the model and continuous
stock AVM output on **1,102 pictures**. The [measurement
record](../boards/scu200/source/camera/imx477/verify/av2-quality-rtl.json)
contains the digests and timing ranges. The timed run reset at each
model key. A second direct planar run overlapped groups by one frame
as in the current checker to verify all 43 adaptive refresh decisions
across the four clips.

| Camera input | Pictures | First byte in cycles | Latest final byte in cycles | Peak key exception bytes |
|---|---:|---:|---:|---:|
| Chart | 500 | 42,411–42,475 | 3,017,620 | 27,108 |
| Motion | 500 | 42,335–42,475 | 3,017,940 | 27,028 |
| High gain | 90 | 42,411–42,475 | 3,009,948 | 16,440 |
| Spliced cut | 12 | 42,335–42,475 | 3,016,851 | 26,998 |

The timed input last transferred at cycle 2,897,861 or 2,897,862.
The latest final byte was at 16.096 ms from the start of the
synthetic frame. No planar stalls occurred and the FIFO held at most
one word in the two-cycle input test. The separate one-cycle burst
test on the first 12 high-gain and all 12 cut pictures reached 479 of
1,024 words with zero stalled planar transfers. Natural clips remained
within the 32,768-byte exception RAM. These bounds describe these
recordings and the seeded consumer stalls only.
