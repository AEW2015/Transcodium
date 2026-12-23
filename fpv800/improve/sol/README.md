# Spatial motion experiments

The eleven-choice and fifteen-choice overlays start from the same immutable
`F/build/map_view/inputs` and `H/build/map_ready/inputs` RTL. They run at the
existing clock and accept the same native geometry, 8-bit gain, 4-bit motion
price, AQ mode, reference record size, and 64 DWORD spacing. Neither sends a
reference over PCIe. The codec trials use native 854×480 input, 30 fps, Q160,
gain 1, price 4 or 5, AQ 15, center allocation 6, causal 90-frame refresh with
cut detection and the existing bit-exact edge conditioner. The only clips used
for search were 01 and 02, frames 0 through 89 or shorter prefixes.

## Staging

From `fpv800`, make a new private copy under `improve`. Run exactly one of

```sh
python3 -B improve/sol/stage.py improve/PRIVATE/rtl
python3 -B improve/sol/fine.py improve/PRIVATE/rtl
```

The first command selects 11 vectors. The second selects 15 and internally
applies the common changes. Neither should be applied to already modified
files. Both verify the original digests before editing. The callable
`stage(directory)` returns a filename-to-digest map. The overlay scripts
share the local `stage` module. Add `improve/sol` to the Python module path when
calling `fine.stage` directly.

| Candidate IDs | Luma displacement (pixels) | Incremental work per coded inter block |
| --- | --- | ---: |
| 0–8 | Original center and eight ±16 neighbors | 144 column reads |
| 9–10 | −32, +32 horizontally at y=0 | 32 more column reads |
| 11–14 | −4, +4, −8, +8 horizontally at y=0 | 64 more column reads |

The common overlay adjusts legality for the six-pixel visible tail and masks
fully padded blocks. Invalid scan positions issue valid co-located reads and
cannot win. A registered legality shift advances only on the final accepted
column of a candidate. The replay register independently loads the selected ID.
IDs remain four bits wide throughout the spatial history, worker and syntax.
For all 11 choices the 6-row cache, inward read order and replacement protocol
are unchanged. The spatial cost adds two nominal bits for class 5, on top of
the existing three-bit premium per axis exceeding 16 pixels. Every original
9-by-9 pairing keeps its prior estimated rate. The syntax now uses 4-bit signed
differences for up to ±4 blocks, a fifth horizontal offset bit at logical CDF
address 575 and a new seed in the existing physical CDF word 404. This covers
48- and 64-pixel differentials. The directional signs and integer offset bits
were checked with actual independently decoded AV1 streams.

### Exact color in the 15-choice overlay

A displaced luma block can straddle two reference blocks, so the stored U and
V predictors can differ within the nominal 8×8 chroma region. The 17th
128-bit LAST beat stores **four interleaved U,V pairs in the low 64 bits**.
Each pair describes a 2×8 chroma strip. Its high 64 bits are zero. The lookup
reuses the stripe refill, with two additional inferred 512×32 memories. No
additional LAST record transfers are needed. The lookup of adjacent chroma
records overlaps the luma search. The four-strip average is used for DC
quantization. Each strip independently adds and clips its predictor plus the
sign-extended residual, including at either saturation limit. Vertical motion
still moves by whole blocks. All displacements are integer in both luma and
chroma. Four-pixel units require a six-bit signed differential from −16 to +16.
The class, sign and offset bits cover every resulting distance through 64.

Use the existing `next.terra.strips.Strips` repacker for the 15-choice overlays.
The older `Columns` layout expects eight color pairs per record and fails at
frame 0 in the explicit negative tests. The 9- and 11-choice versions use the
standard single-pair `review.last.Repack` layout. A decoder hash comparison
requires the proper layout even if the decoded chroma is uniform.

## How the tests work

* The F model feeds the real strip store, reference RAM, motion engine and
  residual/entropy lane directly. It offers 96 pixel words and 64 spacers per
  block with backpressure. Its clocks exclude the PCIe transport and footer.
  Every scan observes exactly 16 columns per candidate. A shadow queue compares
  the predicted context, MV, and neighbor state against what entropy accepted.
  A separate C++ model indexes the preceding frame in Morton order, checks
  each chosen luma column, assembles the expected interleaved UV beat and
  checks each replay. It also checks the target credit, geometry and number
  of accepted class-5 CDF events.
* The H model runs the real H ingress at one clock per AXI beat, with the
  287,744-word LPC7 request and transport footer. The existing simulation AXI
  responder introduces burst gaps, independent channel stalls and refresh
  pauses. It checks addresses, transaction sizes, page boundaries, committed
  memory contents, responses and counters. Each inter picture reads 15,232
  256-bit beats, writes 15,232 and verifies 15,232. Keys omit the prior read.
  The H model checks replays against committed records before parsing the real
  host envelope. Both ingress and H reference work are included in H cycle
  measurements. Compare candidate counts *within* each model. The difference
  between F and H absolute cycle counts also reflects testbench boundaries.
* Both libdav1d and libaom decode the full AV1 stream. The harness compares
  the complete uncropped pixel hashes and all 487,424 bytes of reconstructed
  LAST per frame against the RTL write stream. All filters, sources and key
  positions match across each paired comparison. A synthetic alternating
  displacement sequence covers both signs of class 5, including ±64.
* The quality comparison crops to 854×480 then uses bicubic interpolation to
  1920×1080 for comparison against the unfiltered source. Results use VMAF,
  VMAF NEG and float SSIM at the same prefix length. Counts include the
  complete OBU payload. The rolling check covers each 30-picture window.
  These are codec simulations. They do not establish FPGA timing closure,
  delivery deadlines, camera latency, link behavior or holdout scores.

## Reproducing the checks

Run from `fpv800/improve/sol`. Each build uses the local Verilator image with
no network. The original mapped inputs, existing benchmark clips, host
conditioner, AV1 decoders and reference validators remain read-only.
`build-h15.sh` reuses the instrumented wrapper from `build-h.sh H11`.

```sh
bash build.sh F9
bash build.sh F11
bash build.sh F15
bash build-h.sh H11
bash build-h15.sh H15
bash oracle.sh
bash run.sh stress.py
bash run.sh hcheck.py
bash run.sh h15check.py
bash run.sh measure.py --frames 4 15:5
bash run.sh measure.py --frames 30 11:5 9:5 11:4 9:4 15:5 15:4
bash run.sh measure.py --frames 90 11:5 9:5 11:4 9:4 15:5
bash run.sh pairedh.py
python3 -B verify.py
python3 -B report.py
```

The two final commands work with just the compact receipts and staged CAD
inputs. To force completely new trials, use a fresh private directory for
these scripts under `improve`, preserving their relative depth. Prior receipts
are reused by the experiment drivers when present. All raw video, command
envelopes, AV1 packets and reference bytes are temporary. Compiler products
are removed after verification. The per-picture CSVs, checksums, summaries,
source scripts and unit-test counts remain.

The direct selector oracles use complete spatial histories independent of
the RTL circular buffer. Each ran eight full frames split between native 360p
and 480p geometries, plus ten abort/restart tests, yielding 11,518 accepted
blocks. The tests cover arbitrary stalls, all 16 pressure and price codes,
illegal vectors, exact ties, visible tails, and priced costs above 65,535.
The 11-mode synthetic F and H runs produced **identical OBU and reconstructed
picture digests**, including 838 class-5 events across four inter frames.
See [stress evidence](results/stress.json), [H AXI counters](results/H11-stress.json)
and [verified CAD digests](results/rtl.json). The frozen horizontal syntax
builds on `next/terra/stage.py`. The finer chroma path adapts
`next/terra/packed.py`, and the reference validator uses
`next/terra/strips.py` directly.

## Quality and timing

Equal weight is given to the two clips. Comparisons with the same prefix
length use the same source bytes, edge conditioning and key schedule. The
principal rate and timing results are in [paired.csv](results/paired.csv)
and [scenes.csv](results/scenes.csv). F denotes the direct codec and H the
clocked AXI model with actual ingress and simulated transport stalls.

| Model at price 5 | Prefix per scene | VMAF | NEG | SSIM | kb/s | Peak B | Peak 30 B | Mean codec ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| F9 | 30 | 21.139 | 17.964 | .75957 | 696.42 | 3307 | 98664 | 4.882 |
| F11 | 30 | 21.245 | 17.982 | .76105 | 696.10 | 3307 | 98614 | 5.535 |
| F15 | 30 | 21.761 | 18.366 | .76046 | 697.14 | 3308 | 98641 | 6.843 |
| H11 | 30 | 21.284 | 17.963 | .76093 | 696.03 | 3309 | 98610 | 5.877 |
| H15 | 30 | 21.723 | 18.375 | .76049 | 697.14 | 3309 | 98637 | 7.185 |
| F9 | 90 | 29.547 | 24.822 | .80954 | 705.12 | 3318 | 98689 | 4.913 |
| F11 | 90 | 29.597 | 24.886 | .81142 | 704.98 | 3316 | 98642 | 5.585 |
| F15 | 90 | 29.722 | 25.069 | .80889 | 706.00 | 3322 | 98671 | 6.930 |

On the longer F test, moving from 11 to 15 vectors added 0.125 VMAF and
0.183 NEG but reduced SSIM by 0.00253 and added 1.346 ms. Clip 01 gained
0.393 VMAF, while clip 02 lost 0.144. The fine vectors were used 8,747 times
among 155,904 inter blocks on 01 and 2,657 times among 159,488 on 02.
The 11-choice design gives the stronger responsiveness and SSIM tradeoff
on these tests. The 15-choice design is worth validating on hardware if
recovering more detail during fast horizontal motion is the priority.

Price 4 in the 11-choice design raised SSIM to .81412 at 29.440 VMAF
on these same 90-frame prefixes. Price 5 retained more VMAF and NEG.
The peak 15-choice payload left only 11 bytes below the nominal 3,333-byte
per-picture budget. These short sequences cannot certify the cap on other
material. All comparisons use unfiltered decoded images at the receiver.
