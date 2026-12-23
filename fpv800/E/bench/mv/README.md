# Decoded block use in Transcodium AV1

[Summary](results/summary.csv) gives pooled results by physical FPGA capture group.
The [verification record](verification.json) covers the decoder fields and
independent checks. The input to extraction is the recorded OBU stream and its
receipt. No encoder simulation, source motion estimates or image matching
enter the reported counts.

## Complete videos

Each row pools all 16 films. Percentages use inter blocks overlapping the
render rectangle. The POV column restricts the same measure to clips 01–04.

| Capture | Keys | Nonzero motion | POV motion | Skip |
|---|---:|---:|---:|---:|
| E 480p | 495 | 0% | 0% | 27.60% |
| F 480p | 495 | 22.67% | 34.12% | 29.58% |
| F 480p, code 9 | 495 | 9.63% | 15.06% | 28.15% |
| J 540p | 495 | 0% | 0% | 28.26% |
| E 480p, adaptive refresh | 184 | 0% | 0% | 27.88% |
| F 480p, code 9 and adaptive refresh | 184 | 9.52% | 14.95% | 28.43% |
| J 540p, adaptive refresh | 185 | 0% | 0% | 28.67% |

The adaptive F camera run used only 25 nonzero vectors in 1,537,380
visible inter blocks (0.00163%). The complete videos exercised this feature
far more often. These are block counts. They do not measure perceived quality,
camera motion in pixels per second or piloting safety.

## Reading the data

Every scene has a compact unsigned-byte array in its group's result directory.
The array covers the entire coded surface, including padding to whole 64×64
superblocks. Each item represents one coded 16×16 block. A visible block has
at least one luma sample inside the original render rectangle. Partially
visible blocks count once. The block percentages give each block equal weight,
including those touching the edge. The numerator and denominator for the
visible rates exclude fully padded blocks. Both exclude keyframes.

- The keyframe column counts pictures. Key blocks use intra DC. All other
  blocks use the single LAST reference. An identity GLOBALMV uses zero motion.
  NEARESTMV inherits a nonzero vector and NEWMV signals a new one.
- Transform skip omits the coefficient syntax while retaining the prediction.
  It can coincide with motion. It is independent of dropped pictures.
- The default rates pool the corresponding counts. The scene mean columns
  give each video equal weight. POV totals use clips 01–04.
- Camera replays use previously stored camera footage. Live runs are separate
  captures of different camera intervals. A skipped source frame has no
  encoded blocks. Source-frame IDs are retained in frames.csv.

| Batch | Physical evidence | Scope |
|---|---|---|
| baseline | boardE, boardF, boardJ | 16 short replays and one recorded camera replay for each supported profile |
| finalists | boardF-mv9 and five live90 or retest-live90 captures | 16 short 480p replays, live results reported separately |
| live30 | boardE-live1–3, boardF-live1–3 and boardJ-live1 | Live camera at 360p, 480p and 540p with 30-picture refresh |
| e30, f30, j30 | boardE-full, boardF-full, boardJ-full | Complete files, periodic key every 30 pictures |
| f9 | boardF-tuned-full | Complete 480p files, motion code 9, key every 30 pictures |
| e90, j90 | boardE-retest-full, boardJ-retest-full | Complete retest files, maximum 90 pictures between keys |
| f90 | boardF-refresh-full | Complete 480p files, motion code 9, maximum 90 pictures between keys |

The complete batches each contain 14,850 encoded pictures over 16 independent
videos. Motion code 9 requires an improvement of 8 luma SAD units per visible
sample. Code 0 uses 2. These thresholds are verified separately from extraction.

[Paired counts](results/paired.csv) compare identical 480p inputs with the
same keyframe indices. Moving and stationary identify the F choices. Each
comparison counts skips in E and F at those same coordinates and times.
The tables include changes in retained coefficients and past reconstructions.
They cannot isolate the effect of changing just one vector.

Read an example from this folder using NumPy.

    import json
    import numpy as np
    from pathlib import Path
    directory = Path("results/f90")
    manifest = json.loads((directory / "manifest.json").read_text())
    with np.load(directory / "boardF-refresh-full_F-480p30_01.npz") as data:
        block = data["codes"][1]             # second frame, [coded block y, x]
    dy_dx = np.array(manifest["offsets_dy_dx_pixels"])[block & 15]
    skip = (block & 16) != 0
    last = (block & 32) != 0
    newmv = (block & 64) != 0
    nonzero_mv = (block & 15) != 0

The vector points from the current block to the selected block in the previous
picture. Its units here are luma pixels. Within this restricted profile, a byte
of zero identifies an intra block. Each manifest includes the bit definitions,
CSV digests and decoder identity. The raster hash in scenes.csv covers the
uncompressed row-major array. Every saved array is reopened and recounted
by [summarize.py](summarize.py).

## Decoder and independent verification

[mi.py](mi.py) checks the trace and OBU digests, rebuilds packet headers and
requires exactly one decoder picture per packet. It invokes the installed
libaom 3.13.1 AV1 decoder and AV1D_GET_MI_INFO at the top-left 4×4 MI
coordinate of every fixed 16×16 coding block. [extract.py](extract.py) checks
block size, reference, mode, motion alignment and range. The API copies a
build-specific MB_MODE_INFO. The code accepts only the recorded x86-64
library SHA-256. Other builds require their own ABI review.

| Offset in the pinned 176-byte record | Meaning checked |
|---|---|
| 0 | Block size 6, a 16×16 block |
| 2 | DC 0, nearest 13, global 15 or new 16 |
| 8, 10 | Signed little-endian row and column displacement in eighth pixels |
| 16, 17 | Intra or LAST plus unused second reference |
| 144, low bit | Transform skip |

[fields.py](fields.py) checks candidate field positions on known data.
[verify.py](verify.py) then checks their interpretation using separate evidence.

1. The 107-picture E skip test supplies 176,768 Morton-ordered packed
   coefficient records. All 48,866 decoded skips match the exact block
   coordinates predicted by the retained levels and the monitored skip
   symbol context totals. A second bitstream with identical reconstructed
   pixels and original entropy syntax produces zero skips.
2. Physical E, F and J scene 01 captures exercise both edge masks and the
   larger coded surface. [reference.py](reference.py) independently decodes
   through dav1d. For F, each preceding decoded frame and the current
   native input supply the nine legal-position SADs. The tests compare every
   observed vector to the best legal candidate after the gain gate. They also
   reconstruct the spatial candidate ordering to check NEWMV vs NEARESTMV.
   Every skipped block must reproduce the selected prior Y, U and V samples.

## Reproduce

From fpv800 run the following for one existing physical capture. The scripts
use the existing notebook Python and its adjacent FFmpeg executable.

    py="$HOME/amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/python"
    "$py" -B E/bench/mv/verify.py
    "$py" -B E/bench/mv/extract.py --name demo --expect 1 boardF/F-480p30/01

Run the complete offline sweep with bash E/bench/mv/run.sh. The workflow
writes only to this analysis folder and requires the archived evidence and
fixtures already on the host.
