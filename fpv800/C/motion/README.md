# Measuring a possible motion search for C

**Try nine block-aligned vectors first.** Comparing collocated LAST with its eight 16-pixel neighbours reduced pooled prediction error by 16.33%. Requiring at least one luma level of mean improvement retained a 15.85% reduction and selected motion in 29.48% of visible blocks. At a two-level threshold those figures were 15.05% and 22.14%. The wider ±32 grid needed 25 candidates for a 19.78% ungated reduction.

This is a separate offline study. [The selector](aligned_sad.sv) ran in Verilator. It has no connection to the C bitstream. All numbers below concern luma prediction, compute cost or memory sizing. The study measured no encoded quality, bitrate or hardware latency gain from motion compensation.

## Measurements

For each of 16 B board replays at 854×480 and 30 fps, the software compared native frames 1–29 against the preceding **decoded** B frame. Native I420, OBU, trace and decoded digests were verified against the original capture and [decoder review](../../review/board-last.json). Reconstruction came from libdav1d at 896×512 with coded borders intact. Both decoders had agreed in the review. These are fixed historical references. Later predictions would change after a motion-coded frame.

Each visible 16×16 block was scored by sum of absolute luma differences (SAD). The final six columns use six samples per row. Displacements that moved visible samples outside the visible picture were excluded. The collocated predictor wins ties. Pooled reduction is one minus the ratio of total candidate SAD to total collocated SAD over 751,680 blocks in 464 inter pictures. The mean of the 16 per-clip percentage reductions for the nine aligned candidates was 15.17%, with a 0.42–40.32% range. Bando and Freestyle Peak reached 30.45% and 28.75% respectively.

| Integer offsets on each axis | Candidates before edge masking | Pooled SAD reduction | Luma MAE |
|---|---:|---:|---:|
| Collocated | 1 | 0 | 12.98 |
| −1 through 1 | 9 | 7.51% | 12.01 |
| −2 through 2 | 25 | 12.42% | 11.37 |
| −4 through 4, even | 25 | 17.50% | 10.71 |
| −4 through 4 | 81 | 18.59% | 10.57 |
| −8 through 8, even | 81 | 22.27% | 10.09 |
| −16, 0, 16 | 9 | 16.33% | 10.86 |
| −16 through 16 | 1,089 | 27.74% | 9.38 |

[All windows](summary.csv) · [Per clip](clips.csv) · [Per frame](frames.csv) · [Aligned radii and thresholds](aligned.csv) · [Compute estimates](work.csv)

## Standalone selector test

The 16-lane datapath accepts a source block as 16 rows, transposes it, and evaluates nine candidates in 144 column transfers. A pipelined reduction sums the absolute differences and a 16-bit accumulator covers the full 65,280 maximum. A mask discards illegal offsets. The threshold is multiplied by the visible sample count. The test injects perfect matches at masked offsets and different padding at the partial edge.

The [Verilator test](test_selector.cpp) checked every block against a scalar oracle, then each frame against six statistics from the separate exhaustive sweep. All 751,680 blocks passed at threshold one, including 20,316 with handshake stalls. The bench also exercised reset during source load, candidate input, pipeline drain and pending output. Unstalled acceptance to retirement took 169 clocks including control. [Results](selector.json) · [Frame totals](selector.csv)

## In-place memory and timing

The present LAST controller overwrites each block after its collocated read. Motion requires preserving old neighbours. For a ±16 search, retain one 16-line row of blocks above and below the four rows in the current 64-line superblock stripe. Cache all six rows across the full 56-block coded width. Load the stripe before overwriting its old records. When advancing four rows, retain the last two rows and load four new rows. Mask out-of-bounds candidates. The first fill and bottom flush have fewer valid rows. A plain three-row raster ring cannot directly service the current Morton traversal.

This cache holds 6 × 56 × 272 = 91,392 bytes. The dense 128-bit configuration needs 12 depth banks of four EBRs each. With C's existing 149 that is 197 of 208 EBRs before extra controller and coding state. At 30 inter frames/s, pessimistically scanning every padded block, the cache reads 138.49 MB/s for candidates and selected records and writes 14.62 MB/s to refill. The main LAST store still transfers 29.25 MB/s. A prefetched FIFO or equivalent is needed to sustain one 128-bit column per clock through bank changes.

| Assumed cache port | Extra memory | Cache + selector cycles/block | Modeled time for 1,792 blocks |
|---|---:|---:|---:|
| 128-bit | 48 EBR | 203 | 4.37 ms |
| 64-bit | 2 LRAM | 381 | 8.19 ms |

The model uses 83⅓ MHz, the measured 169 selector cycles, one 17-beat refill and a 17-beat replay for the chosen reference. A 64-bit port spends two cycles per beat. The numbers exclude RAM turnaround, stalls, new control, coding, DMA and link serialization. [Sizing alternatives](stripe.csv) include wider searches. These are estimates without placement or timing analysis.

**Pipeline the search ahead of the transform.** Even the 128-bit serial estimate exceeds the 3.62 ms margin between B's 46.38 ms file-replay p95 delivery estimate and a 50 ms deadline. Test overlap with input buffering, stripe fill and the prior block's transform before drawing latency conclusions.

## Remaining codec work

Aligned luma motion moves a whole 8×8 chroma block in 4:2:0, preserving C's two constant chroma levels per block. Smaller even offsets can cross chroma blocks. Odd offsets also need fractional chroma prediction. Both require revisiting reconstruction and storage. The current [tile syntax](../../../rtl/av1_fixed_tile.sv) selects identity GLOBALMV with LAST. Per-block vectors require AV1 mode/context changes, predictor selection, vector residual syntax and CDF updates. The chosen predictor must feed both residual formation and the reconstruction added back into LAST.

A one-bit increase per visible block would spend 48.6 kb/s at 30 fps before any residual savings. Replace the provisional threshold with a rate-aware decision using measured symbol costs, check feedback against independent decoders, then repeat full bitrate, quality and deadline measurements. SAD alone cannot establish a gain.

## Reproduce

Use the archived B board streams, matching `work/*-480p30-30.i420` and the experiment's Python/FFmpeg environment. Build from this folder. The C++ search uses SSE2. The scripts use the existing offline cosimulation image for Verilator and as a compiler fallback.

```bash
PY="$HOME/amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/python"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
./build.sh
"$PY" -B measure.py
"$PY" -B aligned.py
./build_selector.sh
"$PY" -B run_selector.py
python3 -B estimate.py
```
