# Global translation versus local motion at native 480p

**Keep local motion for the next coding experiment.** A single translation provides a useful prediction on some scrolling and panning material. The gain varies with the scene. FPV footage often moves by different amounts across the image. These scores measure luma prediction error before encoding, so they cannot establish compressed quality, link cost or latency.

[Full-file comparison](boardC-full.png) · [Three-second comparison](boardD-extended.png) · [Verification receipt](results.json)

## Measured luma SAD reduction

| Scope | Inter pictures | Global ±16 | Reuse prior ±16 | Global ±8 by 2 | Local ±16 | Local with gate 2 |
|---|---:|---:|---:|---:|---:|---:|
| C full, all 16 | 14,355 | 2.29% | 1.68% | 5.07% | 19.21% | 18.08% |
| C full, POV 01–04 | 3,915 | 2.07% | 0.91% | 3.15% | 29.40% | 28.05% |
| C full, article 16 | 870 | 20.74% | 20.04% | 36.70% | 38.16% | 37.41% |
| D windows, all 16 | 1,392 | 2.32% | 1.46% | 5.34% | 19.93% | 18.94% |
| D windows, POV 01–04 | 348 | 2.55% | 0.88% | 3.13% | 29.82% | 28.59% |
| D windows, article 16 | 87 | 19.02% | 18.50% | 37.04% | 37.29% | 36.56% |

C covers 14,850 source pictures and 23,255,100 visible inter patches. Reusing the previous aligned displacement increased SAD relative to center on 275 pictures. Using the finer previous displacement increased SAD on 1,300. The full-picture minimum needs the entire current input. Reusing a past estimate avoids that dependency but can carry motion through a change of direction.

A global default plus local corrections needed 5,769,117 correction decisions compared with 6,091,752 nonzero choices for the gated local search, a 5.30% decrease in count. Their pooled reductions were 18.05% and 18.08%, respectively. For the 15 full files excluding the scrolling article, the aligned global gain was 1.02%. A whole-picture search is difficult to justify on that evidence alone.

The segment tables retain the benchmark's four fixed groups of four clips and an exclusion of title 16 as a sensitivity check. [C segments](boardC-full-segments.csv) and [D segments](boardD-extended-segments.csv) include the correction-count comparison.

The CPU analysis used one logical CPU at niceness 19. Its wall time was 215.7 s and CPU time including decoder children was 78.0 s. Sum of the analyzer and largest child peak resident sizes was 106.9 MiB.

## What the numbers mean

The source is the current native 854×480 I420 picture. Every predictor reads the **same decoded previous AV1 picture** for that transition. The archived stream determines the next reference even when a tested vector wins. There is no accumulation of changed mode choices and no new bitstream. The study excludes entropy cost, chroma, mode context, queue delays, link losses and decoder timing.

The full C set and the D windows are separate measurements. Both contain the same 16 titles. The D windows sample those titles again and have different prediction histories. Do not pool those rows with C or attribute differences to the transport. Keys are excluded. The first transition after every key resets translation history to zero. Every inter frame contributes 1,620 visible patches. The final column uses six pixels per row. All 409,920 visible luma samples enter every score. A predictor falling outside the visible image substitutes the current patch's co-located LAST samples. The calculation excludes coded padding and does not wrap or rescale pixels.

SAD is the sum of absolute 8-bit luma errors. MAE divides SAD by the visible sample count. Each reduction equals 100 × (center SAD − tested SAD) / center SAD, summing integer errors across all frames first. Negative reductions indicate a loss. Pooled figures give higher weight to frames with larger baseline error. A zero displacement wins ties.

| CSV mode | Choice | Availability |
|---|---|---|
| center | Co-located prediction | Immediate |
| global9 | One vector from −16, 0, +16 on each axis | After measuring the current picture |
| previous9 | Previous transition's global9 winner | Before the current picture |
| sample54 | Minimize SAD over a fixed 6 × 9 lattice of full patches, apply that vector to all patches | After the final probe |
| global25 | One vector on a ±32 grid in 16-pixel increments | After measuring the current picture |
| fine81 | One vector on a ±8 grid in two-pixel increments | After measuring the current picture |
| previous81 | Previous transition's fine81 winner | Before the current picture |
| local9 | Best of the same nine aligned candidates per patch | After each local search |
| local9_gain2 | Use motion if SAD falls by at least twice the visible patch area | After each local search |
| global_plus_local | Start from global9 and switch to the local winner if it saves at least two units per visible pixel | After global search and local correction |

The 54 probes use zero-based block rows 2, 7, 12, 17, 22, 27 and columns 2, 8, 14, 20, 26, 32, 38, 44, 50. This is an estimator for translation applied to native samples. A streaming implementation would need frame buffering or delayed decisions to use the current frame-wide optimum. A fine displacement can cross the current 16×16 block's chroma boundaries and would require revised chroma prediction. A lower correction count is only a proxy for signaling opportunity. No estimate of vector bits is implied.

## Reproduce

From this directory use the existing offline compiler image and camera environment. The first command compiles only a CPU helper. The analyzer reduces its scheduling priority, restricts itself and the single-threaded decoder to one logical CPU, and streams native and decoded pictures without retaining complete clips.

```bash
bash build.sh
~/amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/python -B analyze.py
python3 -B report.py
python3 -B summary.py
```

The analyzer checks input, bitstream and trace hashes against the encoder metadata, then compares the decoded 896×512 I420 digest to the archived two-decoder checks for [C](../../C/results/last.json) and [D](../../C/results/paired-D-last.json). The first Bando transition in each set also runs an independent NumPy oracle for all 105 distinct displacements and every local cost. The report cross-checks each frame sum, scene total, key schedule and CSV digest before drawing the tables.

| Corpus | Frame data | Scene data | Pooled results |
|---|---|---|---|
| C full files | [CSV](boardC-full-frames.csv) | [CSV](boardC-full-clips.csv) | [CSV](boardC-full-summary.csv) |
| D three-second windows | [CSV](boardD-extended-frames.csv) | [CSV](boardD-extended-clips.csv) | [CSV](boardD-extended-summary.csv) |
