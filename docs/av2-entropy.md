# AV2 single-tile arithmetic encoder

[RTL](../codecs/av2/rtl/av2_range.sv) · [Model](../codecs/av2/model/av2_range.py) · [Symbol sequence](../codecs/av2/rtl/av2_syntax.sv) · [Regression](../codecs/av2/verify/test_range.py)

## Arithmetic and context choice

The AV1 [entropy step](../boards/scu200/source/rtl/common/entropy_step.sv)
scales an inverse CDF after dropping six low bits and then adds a linear
symbol correction. This changes the encoded interval relative to AV2.
The new engine derives both endpoints from
[AV2 v1.0.0 §8.2](https://av2.aomedia.org/v1.0.0/index.html#parsing_process_for_symbol_decoder)
and the [probability increment table](https://av2.aomedia.org/v1.0.0/attachments/prob_inc.h).
It implements alphabets of 2 through 8 symbols. For a normalized range
`R`, boundary `C[j]` and alphabet size `N`, it computes

```text
P[j] = 16 floor((32768 - C[j]) / 128) + Prob_Inc[N-2][j]
B[j] = 8 floor(floor(R / 256) P[j] / 128)
B[-1] = R
B[N-1] = 0
```

For symbol `s`, increase the lower bound by `R - B[s-1]`, set the new
width to `B[s-1] - B[s]`, and left-shift both until the width is at least
32768. Literal bits use a separate one-cycle update. They double the
lower bound and add the unmodified width for a one bit. A binary CDF at
16384 has different rounding. The syntax engine supplies the two adjacent
ascending Q15 boundaries before each symbol. The frame header freezes
CDF updates. Neighbor-dependent table selection still applies under
[§8.3](https://av2.aomedia.org/v1.0.0/index.html#parsing_process_for_cdf_encoded_syntax_elements).
Changing the quantizer, prediction tools or CDF update mode requires
checking both symbol selection and header signaling.

## Streaming storage and latency

The 36-bit accumulator holds up to eight pending bits, 15 fractional
bits, at most 12 new normalization bits and a carry. At nine or more
pending bits, dropping one high byte retains at least 16 low bits.
The interval is narrower than 65536, so later updates can carry at most
once into the dropped byte. The writer holds one byte and counts a run
of following `0xff` digits. The next decisive digit releases the held byte
and resolves the entire run to zeros on carry or ones otherwise. A
24-bit count bounds this delay without storing all deferred bytes.
Termination picks the first point in the interval with bit 14 set and
all lower bits clear. The resulting partition already includes the
[required trailing bit and padding](https://av2.aomedia.org/v1.0.0/index.html#exit_process_for_symbol_decoder).

Inputs and outputs transfer on rising clock edges with ready and valid
both asserted. Mark the final token with `in_last`. On a malformed
interval or counter overflow, `error` stays high until reset or abort.
Discard the whole open tile, including any bytes already emitted.
A long carry chain can delay the first byte until termination. Consumers
should accept up to one byte per clock and distinguish that first
transfer from a complete packet with a known length.

For this 16×16 DC subset there are 510 superblocks, each with 15 internal
partition nodes and 16 leaves. The two decisions per node cost 15,300
CDF symbols. An inter leaf needs at most 5 mode decisions, 6 luma and
3 per chroma plane. This bounds CDF work by 154,020 symbols. Maximum
levels 666 and 333 need at most 22 luma and 20 chroma escape bits,
plus two chroma signs, for 522,240 literal bits. The
[level test](../codecs/av2/verify/test_level.py) separately bounds the
tile at 109,286 bytes.

In the original DC profile each CDF symbol takes five active clocks and each bypass bit one. The
digit checks, carry processing, output and return to token input cost at
most four further clocks per byte in aggregate, including deferred
runs. That gives **1,729,485 clocks** as a conservative arithmetic engine
budget, including one spare terminal clock. At 187.5 MHz this is 9.23 ms
of service. Source waits, syntax stalls, sink stalls and packetization
need separate accounting. This bound alone cannot establish camera cadence.

## AC luma profile

The [AC symbol engine](../codecs/av2/rtl/av2_ac_symbols.sv) emits a nonzero
16×16 luma transform block from EOB through the final sign or escape.
The enclosing syntax logic still owns the skip flags. It tests **all**
Y coefficients when deciding whether Y has residuals. Only the two
neighboring DC signs vote on the current DC sign. A zero DC contributes
no vote even when the block has AC detail.

The Q80 model fixes the reduced transform set to 2. Intra DCT_DCT is
implicit and inter DCT_DCT uses index 1 for every reachable EOB context.
There is no secondary transform, parity hiding or trellis quantization.
The first `N` scan positions include DC, with `N` configurable from 2
through 64 in the symbol engine. For frequency coordinates `(u,v)` set
`d = u+v`. The scan index is `d(d+1)/2 + u`. At `N=36` this keeps all
diagonals through 7. The AC port packs signed eight-bit values starting
with position 1 in the low byte. Hold the block, key flag and DC sign
threshold stable from the one-cycle start pulse through acceptance of
the last token.

[AV2 §5.20.7.27](https://av2.aomedia.org/v1.0.0/index.html#coefficients_syntax)
codes magnitudes in reverse scan order. The [Python model](../codecs/av2/model/ac_symbols.py)
looks up five neighbors in a raster map. RTL retains up to 25 clipped
magnitudes. Relative offsets `d+1`, `d+2`, `2d+3`, `2d+4` and `2d+5`
supply the five context inputs without a multiport coefficient RAM.
A second reverse pass emits AC sign literals, the contextual DC sign
when required, and interleaved high-range bits. The low-frequency
region covers the first ten positions. The high range starts at
magnitude 8 there and 6 elsewhere. Rice order adapts to preceding
high-range excesses within this transform. The reference implementations
are [AVM encodetxb.c](https://github.com/AOMediaCodec/avm/blob/v1.0.0/av2/encoder/encodetxb.c)
and [hr_coding.c](https://github.com/AOMediaCodec/avm/blob/v1.0.0/av2/common/hr_coding.c).
The [table generator](../codecs/av2/verify/gen_ac_tables.py) packs
63 Q15 distributions plus one binary row. Regenerate the checked-in
RTL with `python3 -B codecs/av2/verify/gen_ac_tables.py > codecs/av2/rtl/av2_ac_tables.sv`.

With a continuously ready consumer, each base magnitude takes three
clocks and its optional extension takes one additional clock. The
engine can fetch the next coefficient while the preceding token waits.
The separate arithmetic engine uses four active clocks per CDF symbol
when `FAST=1`. It counts leading zeros during interval subtraction and
skips a redundant digit check when the accumulator has at most eight
pending bits and the tile remains open. The default `FAST=0` retains
the DC timing schedule. In Icarus with the sink ready, the same
32,768-token pseudorandom partition produced 10,579 bytes in 189,606
clocks with `FAST=0` and 150,449 with `FAST=1`. These are arithmetic
engine service times. Dense AC inputs can exceed the DC byte and
service bounds above.

## Reproduce the checks

Run at the repository root with Python 3.11+, C, C++17, Make, Icarus,
Verilator and the [pinned AVM build](../codecs/av2/tools/build-avm.sh).

```bash
python3 -B codecs/av2/verify/test_range.py --rtl --avm
python3 -B codecs/av2/verify/test_ac_symbols.py --avmdec codecs/av2/tools/build/bin/avmdec
python3 -B codecs/av2/verify/test_level.py
python3 -B codecs/av2/verify/test_range_burst.py
```

The first test uses 73 deterministic arithmetic partitions, 41,113
tokens and 14,436 output bytes. The Python encoder keeps an arbitrary
precision interval. A separate Python decoder checks termination.
Icarus checks both FAST settings with and without stalls, including reset, abort,
invalid symbols and an intentionally undersized run counter. The
[C oracle](../codecs/av2/verify/av2_range_avm.c) decodes the actual
simulated payloads one symbol at a time with
[AVM v1.0.0](https://github.com/AOMediaCodec/avm/tree/v1.0.0/avm_dsp)
and compares against the reference encoder. These checks passed.
The SHA-256 of the concatenated arithmetic partitions is
`243670cbbd0af5509824f8f7b8a489e1119249505a574916e5e48dd8259820d7`.

The AC test checked 1,143 blocks and 67,225 tokens for `N=2,36,64`
against the Python oracle in Icarus, including a reset with a held EOB,
random backpressure, long zero gaps, signed extremes and Rice escapes.
Separately, the stock AVM decoder matched all 9,331,200 visible samples
of a key and two inter frames produced by the Python model. That
synthetic stream varies EOB through 64, including nonzero AC with zero
DC. It checks entropy and reconstruction independently of camera ingress.

The original DC burst test uses the actual SU45P post-ISP FIFO and planar converter
RTL. Synthetic YUYV arrives at one pair per clock during each active
line. The line cadence follows the
[2,333-line sensor setting](../boards/scu200/source/camera/imx477/host/start_sensor_jtag.tcl)
at 12,000 sensor clocks per line, 840 MHz sensor timing and a 187.5 MHz
codec clock. Clock fractions accumulate across lines. The driver verifies
every planar input word and frame tag, the model checks tile bytes, and
stock `avmdec` verifies every visible reconstructed sample. This simulation
begins after CSI-2 and the ISP.

| Full-screen Y, U and V values in successive frames | Sink | FIFO peak in words | Largest tile in bytes | Latest terminal transfer in cycles |
|---|---|---:|---:|---:|
| 128, 16, 235 | Always ready | 479 / 1,024 | 90,303 | 2,988,853 |
| 0, 255, 255, 0 | Seeded stalls | 479 / 1,024 | 96,483 | 2,994,127 |

Both Verilator runs passed with zero stalled planar words. The latest
completion across these seven pictures was 15.97 ms after synthetic
SOF. A frame period is about 6,249,107 cycles. These results apply to
the two generated clips and the specified traffic pattern. A sink that
stalls indefinitely can still cause input loss.

To exercise a real overflow in the simulated camera FIFO, hold the
receiver stalled during picture 1 until the FIFO fills. Use a new output
directory for each replay.

```bash
work=$(mktemp -d)
python3 -B codecs/av2/verify/sequence.py "$work"
bash codecs/av2/verify/stream.sh "$work/three.i420" "$work/overflow" --burst --overflow 1
test ! -e "$work/overflow/0001.tile"
cmp "$work/0000.tile" "$work/overflow/0002.tile"
```

The FIFO reached 1,024 entries in picture 1. The encoder kept the offered
beat stable for 303,403 clocks, then aborted the damaged tile. Picture 2
restarted with a 6,070-byte key identical to the neutral model key.
Use `--fault 1` to signal a camera fault directly or `--reset 1` to reset
halfway through a picture. The zero-based index identifies the picture
that must be discarded in each case.

## Paired diagnostic regressions

Run from `boards/scu200/source/camera/imx477`. The `stage` action works
offline. The tests exercise separate interfaces on either side of the
clock bridge.

```bash
candidate=$(bash ports/av2/build.sh scu200 stage | sed -n 's/^AV2_STAGE_OK //p')
python3 -B ports/av2/test_pcie.py "$candidate"
python3 -B ports/av2/verify_pair.py "$candidate" --layout 3
```

Icarus verified cam7 requests, stale cam6 rejection, payload widths,
write fences, prefetch, capacity limits and queue recovery. The second
test exercised the staged AV2 encoder and paired adapter in Verilator
with output stalls. It supplied four synthetic pictures, including a
zero-DC luma step in the AC key, a luma square and a separate chroma patch. Both host parser modes produced
the model packets. The paired parser also recovered all 3,133,440 input
bytes per picture. Stock AVM matched the reconstructed visible planes
with concatenated SHA-256
`f300ed2ff54a98f3b375d4995cf261275271f7b1e0f74ef97f1dbea57d2bddb6`
for layout 3. The four AC tiles contained 6,085, 3,721, 2,750 and 4,150
bytes. The original DC layout 2 retained the hash
`ab9a58449f9464a82883bb458faf01479867d110ed504ac0ccaa55a566d29541`.
The interconnect, host DMA and sensor require separate board tests.
