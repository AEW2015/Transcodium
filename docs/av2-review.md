# AV2 on a memory-limited camera FPGA

[Implementation and build](../boards/scu200/source/camera/imx477/ports/av2/README.md) · [AV2 syntax](av2-spec.md) · [Entropy coding](av2-entropy.md) · [Paired benchmark](av2-host.md)

## What the literature predicts

* The [AV2 v1.0.0 specification](https://av2.aomedia.org/v1.0.0/index.html)
  defines what a decoder must reconstruct. It leaves the encoder free to
  search a narrow set of legal modes. This makes an exact constant-block
  reconstruction possible. All reference samples must still agree with the
  decoder. The [AVM v1.0.0 release](https://github.com/AOMediaCodec/avm/tree/v1.0.0)
  is the independent playback test. A decoder pass alone cannot establish
  every profile, level, transport or interoperability requirement.
* [Lei et al., ICIP 2026](https://arxiv.org/abs/2605.15800) report
  33.79% VMAF and 29.81% PSNR-YUV BD-rate reductions against AV1 in
  **random access** testing of the v13.0 model. Those numbers describe
  averages over rate–distortion curves. Applying 33.79% to one camera
  clip at 2.739 Mb/s would be unjustified. The configuration here has
  no lookahead, no bidirectional prediction and only one retained key.
* [Nalci et al., 2026](https://arxiv.org/abs/2601.02712) describe how
  transform choice, quantization and coefficient syntax interact. A
  transform selector can depend on the mode and the nonzero coefficient
  positions. That coupling mattered even at EOB 1 in the inter test.
  A fixed set of tables eliminates adaptation storage, but still needs
  the AV2 interval update, context selection, sign, escape and termination
  rules. The AV1 arithmetic step cannot simply receive AV2 tables.
* [Guo, Zhou and Goto, IEEE TMM 2014](https://doi.org/10.1109/TMM.2014.2350256)
  show a hardware approach to lossless reference recompression for
  HEVC-like video, targeting bandwidth. A variable-length lossless
  compressor still needs space for a worst-case frame. For this FPGA,
  the useful principle is preserving the decoder's exact predictor.
  Restricting **what gets coded** makes the reconstructed reference
  compressible by construction. The cost is visible loss of detail.
* The immediate engineering control is the
  [adaptive AV1 camera](https://github.com/AEW2015/Transcodium/tree/e234af53d5595ac177f96f388f7babcc5dda8347/boards/scu200/source/camera/imx477/ports/su45).
  It preserves luma AC coefficients in an 88 KiB key store. Its measured
  performance is the appropriate target on this input. No published
  software BD-rate or ASIC gate count is used as an FPGA resource estimate.

## Sizing the J31 stream

The two-lane RAW12 camera supplies 62.208 million visible pixels/s at
30 fps. The active payload alone needs 746.496 Mb/s before CSI-2 framing.
The existing receiver and ISP generate 8-bit 4:2:0. Eight extra luma
lines and four extra rows per chroma plane complete the last superblocks.
A padded picture is 3,133,440 bytes. One raw picture needs at least 680
36 Kib RAM blocks even with perfect packing. All 72 SU45P blocks together
hold 331,776 bytes before port-width and banking costs.

The active circuit keeps one 64-row luma strip with overlap and a
compressed key. At 8,160 positions it retains 24 bits of sample means and
70 bits of coefficient tags per position. Rounding the address space to
8,192 entries gives 96,256 bytes. Adding the 32,768-byte exception RAM
gives 129,024 bytes or **126 KiB**, about 24.3 times smaller than padded
I420. These are logical storage requirements before BRAM packing.
See the [strip banking and forward transform](av2-forward.md) and
[actual routed utilization](av2-hardware.md).

Key prediction uses sums of decoded bottom and right edges. The inter
encoder estimates residuals from co-located key means and AC levels.
The compressed state omits full reconstructed pixels, so the estimate
can differ from a transform on a clipped pixel-domain residual. The
decoder always predicts from the decoded key. Inter frames never update
the reference, limiting propagation of this approximation. The
[offline oracle](../codecs/av2/model/ac_encoder.py) reconstructs every
output sample for comparison with stock AVM. No FPGA memory contains a
complete raw picture. Raw DMA is a one-way diagnostic copy on SCU200.

At 187.5 MHz the nominal budget is 6,250,000 cycles per picture, about
6,249,107 at the observed startup30 cadence. A 32-bit planar interface
needs 783,360 accepted words. Input, prediction and byte emission overlap.
The [stress measurements](av2-entropy.md) include a synthetic burst model,
random receiver stalls, full-plane transitions and forced FIFO overrun.
The measured headroom supports a 30 fps expectation for this mode and
traffic pattern. It does not determine a maximum camera frame rate.
The always-ready byte receiver must absorb 187.5 MB/s bursts even on
clips averaging less than 1 Mb/s.

The diagnostic writes 24,480 tagged raw records, one 64-byte footer
and a variable number of tile records. Its DMA size is
`136 × (24480 + ceil(tile_bytes / 128)) + 64` bytes per picture.
The fixed component alone is 99.88 MB/s at 30 fps. Only native coded
bytes including AV2 headers count toward the reported video bitrate.
The host needs the final length and success flag to release a complete
packet. An early entropy byte is useful for transport buffering but
cannot by itself be decoded as a complete picture.

## Which changes helped

The initial DC-only design averaged 6.718 VMAF on the chart. It collapsed
two million visible luma samples into 8,160 constant blocks. The
[spatial test](av2-spec.md#spatial-experiment) motivated retaining the
low frequencies of the 16 × 16 luma DCT and reconstructing boundary
samples exactly. With up to 35 luma AC terms, the [500-frame chart
replay](av2-quality-replay.md) reached 95.537 VMAF at 0.827 Mb/s. The
unboosted 35 / 2 / 0 control reached 93.538 at 0.839 Mb/s.

The selected setting favors strong edges. The standard metric rewards
this more than VMAF NEG does. Chroma remains constant within each 8 × 8
region, and the zero-motion reference makes moving detail expensive.
The 500-frame motion comparison regressed on both rate and quality.
Tests on more independent scenes, explicit motion compensation and
a refresh decision that prices the next key are the highest priorities.
