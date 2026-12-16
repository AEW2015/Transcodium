# AV2 v1.0.0 restricted encoder and independent checks

The active camera uses the [AC profile](av2-quality-replay.md), including
[additional coefficient syntax](av2-entropy.md#ac-luma-profile) and
[level 5.1 High](av2-quality-replay.md#ac-level-check). The source pins,
common header tools and crop below still apply. The DC-only examples,
level 4.0 limits and original test hashes describe layout 2.

The original encoder represents each 16 × 16 luma region and its two 8 × 8
chroma regions with three constant values. That choice makes an exact
reconstructed key fit in 24 KiB of on-chip storage. It also discards nearly
all detail in the [chart benchmark](av2-host.md). The [spatial experiment](#spatial-experiment)
isolates this effect from entropy coding, inter prediction and the choice of
quantization threshold.

## Source pins and reproduction

Use the AOMedia [AV2 v1.0.0 final specification](https://av2.aomedia.org/v1.0.0/index.html)
and [AVM v1.0.0](https://github.com/AOMediaCodec/avm/tree/v1.0.0).
The annotated tag resolves to commit
[`966a7d7cd6fcf60360caf5dc413b2aeeb65e144d`](https://github.com/AOMediaCodec/avm/commit/966a7d7cd6fcf60360caf5dc413b2aeeb65e144d).
Run these commands from the repository root with Git, curl, Bash, GNU
sha256sum, Python 3.11+, CMake, Make, Perl, C and C++17. The first run
needs network access.

```bash
av2=codecs/av2
JOBS=8 "$av2/tools/build-avm.sh"
python3 -B "$av2/tools/check_cdfs.py"
python3 -B "$av2/verify/test_level.py"
python3 -B "$av2/verify/test_packets.py"
python3 -B "$av2/verify/sequence.py" "$av2/tools/build/spec-kii"
python3 -B "$av2/verify/sequence.py" "$av2/tools/build/spec-stress" --stress
```

The [build script](../codecs/av2/tools/build-avm.sh) verifies
[the specification and transform and tile tables](../codecs/av2/tools/spec.sha256),
checks for a clean source tree at the pinned commit and builds stock
`avmdec` and `avmenc` in Release mode with `AVM_TARGET_CPU=generic`.
Tests and generated API documentation are disabled. Set `AVM_IMAGE` to
a local Docker build image to compile in a network-disabled container.
The run here used `vcs3-rp2040-build:22.04`, GCC 11.4 and CMake 3.22.1.
The decoder SHA-256 was
`e0e031e1773eef08a1a2f51b3faf2274bddc5ec687978ec2f8cb888376318e36`.
Binary hashes depend on the build environment. The host checks its local
build record before benchmarking. AVM encoding is available for offline
controls only. No AVM encoder runs in the streaming path.

For a complete native stream or AV02 IVF file the independent decode is

```bash
codecs/av2/tools/build/bin/avmdec --i420 --output-bit-depth=8 -o visible.i420 stream.obu
```

## Header and reference contract

The [packetizer](../boards/scu200/source/camera/imx477/host/av2_packet.py)
maps a terminated tile and its GOP position to one
[Annex B.2](https://av2.aomedia.org/v1.0.0/index.html#length_delimited_bitstream_syntax)
temporal unit. Each LEB128 length includes the OBU header and excludes
the size field itself. A delimiter (type 2) precedes each frame. At position
zero the unit also includes a sequence header (type 1) and a closed-loop
key (type 4). Positions 1 through 119 use a regular tile group (type 7)
with inter coding. A new sequence may start early. The OBU header has no
extension. All pictures use the base layer and immediate output. Framing
needs the completed tile length even though the FPGA can release entropy
bytes earlier.

* [§5.4](https://av2.aomedia.org/v1.0.0/index.html#sequence_header_obu_syntax),
  [Table A.1](https://av2.aomedia.org/v1.0.0/index.html#table-profile-values)
  and [Table 6.3](https://av2.aomedia.org/v1.0.0/index.html#table-bit-depth)
  give sequence ID 0, profile 0 (`Main_420_10_IP0`), chroma format 0,
  depth ID 1 for 8-bit 4:2:0, level index 4 and high tier. The AV1 source
  supplies a 1920 × 1088 coded picture with eight bottom luma and four
  bottom chroma padding rows at 128. A sequence cropping window removes
  eight luma lines. AVM outputs 3,110,400 visible I420 bytes per picture.
* [Table A.3](https://av2.aomedia.org/v1.0.0/index.html#table-interoperability-points)
  permits one embedded layer at interoperability point 0. This stream
  uses one extended layer, one embedded layer and temporal ID 0.
  [Table A.4](https://av2.aomedia.org/v1.0.0/index.html#table-iop-obu-requirements)
  prohibits the multistream decoder operation OBU in this case. The
  optional layer configuration record and operating point set are omitted.
  The Main toolset includes all v1.0.0 tools. The subset below is an
  encoder choice within that toolset.
* [§5.18.2](https://av2.aomedia.org/v1.0.0/index.html#frame_header_info_syntax)
  and [§5.19](https://av2.aomedia.org/v1.0.0/index.html#tile_group_obu_syntax)
  specify a frame header inside the sole tile group. The grid has 30 × 17
  superblocks of 64 × 64 samples in a single tile. Horizontal, vertical,
  horizontal and vertical binary splits give 16 leaves per superblock.
  Luma and chroma share the tree. The header ends with zero alignment.
  The FPGA supplies all block symbols, arithmetic termination and padding.
* The order hint uses eight bits. A maximum distance of 119 to the key is
  below the signed half range. There is one explicit reference slot,
  implicit reference mapping and no long-term ID. Under
  [§7.23](https://av2.aomedia.org/v1.0.0/index.html#reference_frame_update_process)
  the key refreshes that slot and every inter leaves it unchanged with a
  zero refresh mask. All inter predictions use the colocated key block.
  An interrupted key can partially overwrite the anchor. After any abort
  force a fresh key and discard the incomplete unit.
* Inter frames have primary reference NONE and disable cross-frame CDF
  initialization. Both frame types freeze CDF updates. The
  [table check](../codecs/av2/tools/check_cdfs.py) verifies the increment
  table and 200 distinct rows across both quantizer contexts against 24 [pinned files](../codecs/av2/tools/cdf.sha256)
  from [§9.2 and §9.3](https://av2.aomedia.org/v1.0.0/index.html#default_cdf_tables).
  This checks the row values. Context selection still depends on adjacent
  blocks. See the [entropy regressions](av2-entropy.md).
* The transform mode selects the largest size with reduced set 2. The
  encoder uses DCT_DCT, only DC or no coefficients, and no segmentation,
  delta Q, quantization matrices, trellis coding, parity hiding, cross-component
  transforms or secondary transforms. Both deblocking flags are zero.
  CDEF, CCSO, restoration, GDF and film grain are disabled. These choices
  preserve constant decoded blocks across prediction and storage.

## DC reconstruction and reference memory

[§7.13.2.10](https://av2.aomedia.org/v1.0.0/index.html#dc_intra_prediction_process)
reduces to 128 at the first block, the available edge mean at a border,
or `(top + left + 1) >> 1` elsewhere because each edge is constant.
Intra bi-prediction is disabled. For inter, §§7.12 and 7.13.3
give a zero motion vector using the first NEARMV candidate. Spatial
candidates are zero by induction and the fallback is identity. Temporal
motion vectors and global motion are disabled.

The [cam8 motion profile](av2-motion.md) uses Q index 80 on keys
and 128 on inter pictures. They share LUT index 8. Raising the
exponent from 3 to 5 multiplies the decoded step by four. Inter pictures use
coefficient context 1 and their own frozen distributions.

For Q index 80, equal AC and DC steps and a chroma base offset of
`23 - 23 = 0`, [§7.14.2](https://av2.aomedia.org/v1.0.0/index.html#dequantization_functions)
uses table entry 8, value 49 and exponent 3. Removing three fractional
bits gives a dequantized coefficient of 49 times the signed level.
[§7.15.4.1](https://av2.aomedia.org/v1.0.0/index.html#twod_matrix_transform_process)
uses DC entries 64 in both [16-point](https://av2.aomedia.org/v1.0.0/attachments/dct_kernel16.h)
and [8-point](https://av2.aomedia.org/v1.0.0/attachments/dct_kernel8.h)
kernels. Two rounding shifts of (6,13) for Y and (7,11) for U and V yield
the following integer equations with arithmetic right shifts.

```text
d = rounded input mean - prediction
L = sign(d) * floor((abs(d) * scale + 24) / 49)     scale = 128 Y, 64 UV
rY = (49 * L + 64) >> 7
rC = (((49 * L + 1) >> 1) + 16) >> 5
```

The [RTL](../codecs/av2/rtl/av2_predict.sv) computes the magnitude with
`(2675 * abs(d) + bias) >> shift` using (501,10) for Y and (1002,11) for
chroma. The [exhaustive check](../codecs/av2/verify/test_dc.py) verified
this replacement and exact reconstruction for both signs and all 1,022
plane-class and difference combinations. The build runs a
[C oracle](../codecs/av2/tools/check_dc.c) against AVM's dequantizer and
inverse transform. All samples agreed for 2,000 signed levels, including
the extrema ±666 Y and ±333 UV. The default inter deadzone intentionally
sets levels to zero when the absolute mean difference is at most 2.

[Mean reduction](../codecs/av2/rtl/av2_means.sv) takes four pixels per
accepted word and holds per-column partial sums and eight rows of means.
The source may interleave planes within a 16-line band. Each plane must
remain in raster order. The output traverses superblocks in raster order
and leaves in Morton order. The key reconstructs exactly to those means,
so the predictor can save them directly. One reconstructed key occupies
8,160 × 3 = 24,480 bytes, 1/128 of a padded I420 frame. Its declared array
is 8,192 × 24 bits. Row buffers, entropy state and FIFOs are separate.
This is a logical memory count. Changing the transform set, Q index,
filters or prediction requires rechecking the identity before reusing it.

## Level and timing bounds

The smallest level for this coded size is 4.0. Its Main tier allows
12 Mb/s. A two-frame alternating checkerboard with plane values 20 and
230 and neutral bottom padding produced 100,987 key bytes and 96,915
inter bytes, or 23.748 Mb/s at 30 fps. The adaptive refresh policy
repeats that pair. The encoder therefore signals **level 4.0 High**
for all scenes.

[Annex A.4](https://av2.aomedia.org/v1.0.0/index.html#annex_a_levels)
applies to the full coded dimensions. The [bound check](../codecs/av2/verify/test_level.py)
uses both 30 and 30.004 fps with a constant external presentation interval.

| Quantity | Restricted encoder | Level 4.0 High limit |
|---|---:|---:|
| Luma samples per picture | 2,088,960 | 2,359,296 |
| Longer side in pixels | 1,920 | 2,560 |
| Display samples/s at 30.004 fps | 62,677,156 rounded up | 70,778,880 |
| Decode samples/s at 30.004 fps | 62,677,156 rounded up | 77,856,768 |
| Tiles / columns | 1 / 1 | 32 / 8 |
| Tile width / area | 1,920 / 2,088,960 | 4,096 / 9,437,184 |
| References | 1 | 9 at this size |
| Headers in a second at presentation cadence | ≤31 | 900 |
| Native rate at 30.004 fps | ≤26.236 Mb/s | 30 Mb/s |

Level 3.1 allows only 1,065,024 samples. Both tile scaling factors at
4.0 High are 4. At 31 headers/s the tile area times header rate is
64,757,760 against a limit of 547,430,400. Even at the fastest decode
interval of 2,088,960 / 77,856,768 seconds, 38 headers in a second
leave substantial headroom. With a profile picture-size factor of 15
and compression basis of 4, this interval allows 979,200 compressed
bytes and over 7.6 million symbols per picture.

The bound uses the actual [§8.2.6](https://av2.aomedia.org/v1.0.0/index.html#symbol_decoding_process)
integer intervals. Within each 256-value bin of the normalized range
the internal edges are constant. The minimum relative width is at a
bin endpoint. For each symbol the script rounds the worst negative
log probability up in units of 1/256 bit using integer arithmetic. It
maximizes over possible neighbor contexts, both signs and all allowed
DC magnitudes. Each literal costs one bit. The final-to-initial range
ratio is below two, so one extra bit plus termination and byte rounding
suffice. Counting even delimiters and lengths in the native size yields

| Picture | Tile bytes at most | Native bytes at most |
|---|---:|---:|
| Key | 109,266 | 109,299 |
| Inter | 109,286 | 109,298 |

At most 676,260 symbols including literal bits are needed. These bounds
assume the current syntax and fixed Q index. They are independent of
the average bitrate on any test clip.

The packets omit timing metadata. Supply equal picture intervals through
the container or transport. Under [Annex E.4.1](https://av2.aomedia.org/v1.0.0/index.html#resource_availability_mode)
and E.4.4 the check models three decoder buffers, default initial display
delay of three pictures and a 30 Mb smoothing buffer. The decoder and
encoder delay parameters are 70,000 and 20,000 ticks at 90 kHz. A maximum
packet takes under 29.15 ms to arrive at 30 Mb/s, below one output
interval. The one-second earliest arrival window limits queued bits.
Only two previous pictures can still await display when a new buffer
is selected, so any group of n ≥ 4 removals spans at least (n − 4)
display intervals. The first four worst-size packets fit in the startup
allowance. The script also simulates 480 consecutive worst-size packets
for each key interval 1, 2, 30 and 120 at both rates. Both arrival and
presentation deadlines passed. These are model constraints only. They
do not measure camera latency or certify arbitrary timestamps, added
metadata, other profiles or encoders.

## Regressions

The model key, moving patch and return to neutral produced native sizes
6,102, 3,719 and 2,749 bytes. The three-picture IVF SHA-256 was
`783df33aa7369bec7e216cfd3c436e8fffaac6b2d39b8bb0d66a05ed0a9951bd`.
The nine-picture stress run also matched AVM for every visible sample.
[The packet tests](../codecs/av2/verify/test_packets.py) exercise LEB128
boundaries, invalid indices, empty input and the high-rate checkerboard.
They reuse two inter tiles under all 119 order hints for each of two
different closed GOPs. AVM matched all 240 pictures, then separately
all 120 starting at the second key. The full native stream SHA-256 was
`909ee74921ead698162c409226049d346988a25f58053dc4d17b7a2f72159a57`.
These are software checks against an independent decoder.

For the reduction and prediction RTL units, run Verilator with a C++17
compiler. Both tests passed with Verilator 5.032. The mean test accepted
783,360 words and verified 8,160 blocks with a prolonged output stall.
The prediction test checked 40,858 triplets across five full frames and
an interrupted key. These unit simulations exclude synthesis and the
camera. The [paired test instructions](av2-host.md) cover the complete
stream path and archived inputs.

```bash
av2=codecs/av2
mkdir -p "$av2/tools/build"
for n in av2_means av2_predict; do
    verilator --lint-only --Wall "$av2/rtl/$n.sv"
    verilator --binary --timing -j 4 --Mdir "$av2/tools/build/$n" \
        --top-module "${n}_tb" "$av2/rtl/$n.sv" "$av2/verify/${n}_tb.sv"
    "$av2/tools/build/$n/V${n}_tb"
done
```

## Spatial experiment

**Ideal spatial reconstruction only.** This optional CPU experiment uses
no bitstream, rate estimate, motion search, AV2 integer transform or RTL.
It measures the detail lost by two specific approximations. The numbers
are empirical reference points for this clip, without a mathematical
upper bound on VMAF for any family of encoders.

Use NumPy and the same VMAF CLI as the [paired benchmark](av2-host.md).
With `ARCHIVE` set to the cam6 archive root from that benchmark, run

```bash
python3 -B codecs/av2/verify/spatial.py \
    "$ARCHIVE/paired-live/20261215-125925-656293/reference.i420" \
    --frames 12 > spatial.json
```

[The script](../codecs/av2/verify/spatial.py) reconstructs the padded
planes before cropping. The mean test rounds each block to the nearest
8-bit sample, ties upward. The DCT test projects each source block onto
a low-frequency square of a floating-point orthonormal DCT-II, then
rounds and clips once. Chroma dimensions and retained sides are halved,
with at least one coefficient. VMAF v0.6.1 CLI build `17a67b2` scores the
same 1920 × 1080 input in all eight runs. P5 uses nearest rank, which
selects the minimum over 12 frames.

| Luma approximation | Mean VMAF | P5 VMAF |
|---|---:|---:|
| 16 × 16 mean | 6.617 | 6.228 |
| 8 × 8 mean | 41.232 | 40.633 |
| 4 × 4 mean | 78.321 | 77.651 |
| 2 × 2 mean | 92.597 | 91.897 |
| 16 × 16 DCT, retain 4 × 4 | 91.367 | 90.696 |
| 16 × 16 DCT, retain 8 × 8 | 96.819 | 96.077 |
| 16 × 16 DCT, retain 12 × 12 | 97.396 | 96.647 |
| 16 × 16 DCT, retain all | 98.182 | 97.428 |

The full basis reproduced the visible input SHA-256
`6e5b43722ee2ff1e999e76fb7ae812327a8a9995a27e10706d96078cda1d14a1`.
The 16 × 16 mean result exactly reproduced the AVM decode of the
zero-deadzone AV2 run, SHA-256
`8fbf05e1ba84e0764b3a7d91159226c135f8139db82a9633ffb486e308835f36`.
AV1 scored 93.347 on these 12 frames. The match isolates the loss of
within-block detail even when every mean is preserved. This motivates
testing selected AC terms and a matching reconstructed reference. The
8 × 8 retained square alone contains 64 luma terms per block, so its
ideal score makes no prediction about feasibility at AV1's rate or the
SU45P memory cost.
