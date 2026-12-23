# LPDDR4 filtering trials at 800 kb/s

The practical candidate is a native display filter for both F and H. Use the measured hardware comparisons before choosing it for flight. It has no effect on AV1 packet bytes or reference pictures. A separate LPDDR4 CDEF experiment uses filtered predictions and new AV1 syntax. That experiment remains a simulation.

## What ran

The two flight sources were Bando and Freestyle Peak, pictures 0 through 89 from the continuous footage edition. The host supplied native 854×480 I420, the common Sol conditioning and the same automatic key decisions. The H mix encoder used gain code 1, motion price 5 and allocation code 15. Its real RTL ran with a simulated AXI responder. The reference stream matched the earlier H OBU and reconstruction hashes exactly. The in-loop CDEF model used a single luma preset with primary strength 12, secondary strength 4 and damping 5. It added two bytes per picture to signal CDEF. Both dav1d and libaom reproduced each full padded reference in the corresponding model, covering 360 pictures and 175,472,640 record bytes per decoder.

[Admitted traffic](results/release.csv) uses the original host PayloadCap and all AV1 bytes on a synthetic clock. Each transfer takes its measured Verilator cycles at the target 83⅓ MHz and a 2.4 ms host allowance. Source pacing is 30 Hz. The modeled FIFO sends 100 bytes per millisecond. Tiny service jitter admitted 31 raw completions in some one-second intervals before limiting. The highest unguarded interval was 100,223 bytes. Four prefix splits on Bando's reference and six with CDEF limited actual simulated admissions to 100,000 bytes in any half-open second. The longest admission deferral was 1.968 µs. No picture crossed the 50 ms deadline because of that correction. The largest 30-picture sum was 97,011 bytes. These results exclude RF framing, loss, capture, decoder latency and display scanout.

### [Equal-weight flight means](results/summary.csv)

| Option | VMAF at 50 ms | NEG | SSIM | kb/s | Late / 180 |
|---|---:|---:|---:|---:|---:|
| Original H | 27.283 | 23.460 | .81063 | 689.56 | 0 |
| Display filter, first CPU run | 29.305 | 24.354 | .81243 | 689.56 | 0 |
| Display filter, second CPU run | 29.068 | 24.158 | .80835 | 689.56 | 3 |
| In-loop CDEF, zero filter time | 28.323 | 24.589 | .82073 | 685.63 | 0 |

All scores compare against the untreated original 1080p source using identical bicubic enlargement. The first receiver run used normal priority and the second used nice +5. Their p95 CPU filter times on clips 01 and 02 were .374/.423 ms and 2.732/1.172 ms respectively. The experiment did not control competing CPU load. [timing.py](timing.py) replays both sets of elapsed times on the guarded packet timeline, checking every selected picture and late count. The original unguarded timestamps used for the first set of timing samples changed no selected pictures when corrected. The files named `stream.csv` retain raw simulation times and `admitted.csv` contains the protected delivery traces.

The first receiver run improved mean VMAF by 2.022, NEG by .894 and SSIM by .00180. Luma PSNR fell .185 dB. Cb and Cr PSNR rose 1.079 and .796 dB respectively. One midpoint window per clip retained 26 of 230 tracks, down from 32. OCR remained at 3 of 4. Neither source window had object detections. These small samples warrant full-recording checks. A downstream tracker can use unmodified decoded frames while the pilot sees filtered video. The filter is not part of the encoder.

## Receiver application

After cropping to native visible pixels, the filter extrapolates adjacent slopes to estimate boundary steps. It blends two adjacent luma samples on each side of each 16×16 seam and three chroma samples per side on 8×8 seams. Correction tapers to zero for large steps. A capped half-strength 3×3 local contrast correction follows on luma. All operations use only the current reconstruction. The filter does not require side information or future pictures. Its implementation targets the bench CPU's AVX-512 instruction set. It passed an independent integer oracle over 9,223,200 bytes.

```python
from again.terra.receiver import Filter
display = Filter(854, 480)
visible_for_display = display.apply(cropped_i420)
```

Each output is a read-only view of a reusable buffer. Consume it before the next call on that instance. The scorer alternates timing order on each picture and uses a separate serial completion queue for each path. A matched control copies the native picture without filtering. Each path pays its own measured call time. It presents the newest completed picture by the 50 ms deadline, with blank startup scored as zero. Delays and deadlines use the nominal file clock or actual camera dequeue times. The timing covers native postprocessing alone. The existing harness handles encoder timing and AV1 delivery. Neither display method charges task inference, enlargement or decoder time.

From fpv800, run on a completed measurement before retiring temporary source and bitstream media. The output path must be new and outside the trial directory.

```bash
source again/terra/env.sh
"$py" -B again/terra/score.py "$trial" --output "$result" --tasks
```

The scorer checks trace and bitstream hashes, sizes and deadline selection. It reads `encode.json`, `stream.csv`, `stream.obu`, `scores.json` and the original I420 source. The optional `--tasks` uses the existing optical-flow, YOLOX and OCR routines on ten eleven-picture windows per full file, or one midpoint window per live or short trial. It reports per-window counts and pooled totals. All files in the original trial stay unchanged. A 90-picture smoke test including tasks took 12.7–14.2 seconds on this host, with peak process RSS below 352 MiB. Longer runs have more task windows.

- `full` covers the complete available trial. `holdout` covers ticks ≥540 on full non-live files. The receiver state always starts at tick zero.
- `original` is the archived display, `copy` the measured identity copy and `filter` the measured display filter. Each reports VMAF, NEG and SSIM at 50 ms, late counts, fresh frames, blanks and repeats. `late_plus5` adds five milliseconds to each completion before testing the deadline.
- `elapsed_ns` lists measured processing times for each delivered packet. `display_changes` lists only differences from the archived display selection. `identities` and `source_receipts` record implementation and measurement hashes.

## H-specific next experiment

The H simulation verified the active CDEF loop, including syntax, the skip map, padded edges, filtered predictions and full decoder agreement. There is no routed CDEF controller. [Sensitivity estimates](results/cdef-latency.csv) apply 176 clocks per unskipped 8×8 patch from the [tested standalone kernel](../../next/terra/kernel/README.md). The legacy path would miss 96 of 180 deadlines with two engines added serially before prediction. Giving that model the entire theoretical 7.93 ms transfer saving from a shorter input predicts zero misses, or 25 if another 5 ms is charged. These are scenarios, with unchanged clock and no new timing signoff.

A potentially cheaper H design filters the completed raw reconstruction between pictures. Keep one raw LPDDR4 region and two verified filtered banks. After encoding, send the valid AV1 payload and schedule CDEF for the next reference. A single fully occupied kernel takes 15.14 ms per padded frame at the current clock. With a hypothetical 2 ms reserve for background controller and storage work, the legacy model leaves 1.18 ms minimum slack before the next 30 Hz input. A 6 ms reserve instead causes three late frames. The full input transfer credit would raise the 2 ms case to 9.11 ms. An additional raw read, filtered write and verification pass costs 1,462,272 logical bytes per picture, 43.87 MB/s at 30 Hz beyond the existing reference transfers.

This design needs unfiltered two-pixel halos, a skip map, a filtered-bank commit before the next inter, and separate delayed verification of the filtered LAST check. On failure it must invalidate predictions and request a key. Today's H metadata and software expect commit before packet release. A background implementation would change that contract. The latency study assumes complete background work ahead of dependent prediction, without assuming knowledge of future key decisions.

## Reproduction

Use a clean experiment directory at this project path with the existing immutable project dependencies. Keep archived metrics separate when running a fresh screen. Candidate tuning used the first 20–45 decoded frames of each 90-frame prefix. Preliminary `trial`, `tune` and `select` tables compare filters before re-evaluating display deadlines. Their reported times include earlier implementations. The paired tests above use the final SIMD filter.

```bash
source env.sh
taskset -c 6,7,14 bash build.sh
taskset -c 14 bash receiver.sh
python_terra test_receiver.py
python_terra simulate.py --presets 0 51 -n 90 -j 2
python_terra release.py
RUN_LABEL=paired taskset -c 6,7,14 "$py" -B smoke.py
python_terra smoke.py
python_terra timing.py
python_terra cleanup.py
```

The Verilator and SIMD builds use the local network-disabled container. The small CPU library, measurements and source hashes are retained. No generated videos, decoded raw streams or Verilator products are required for reviewing results.
