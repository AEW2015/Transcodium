# Agilex 5 native captures and algorithm comparisons

The Agilex 5 Modular ES lab sent compressed progressive 3840×2160 input over PCIe Gen3 ×4, decoded the admitted stream, downscaled to 1920×1080 and returned a restricted AV1 stream. The following runs used one stream. The camera and paced synthetic tests used different images. [Machine-readable receipts](native-captures.json)

| Physical test | Workload | Observed result |
| --- | --- | --- |
| Packed PIO HEVC → AV1 | 15 synthetic Main-profile pictures, five closed I/P/P patterns with zero motion, repeated 1,200 times | 18,000 pictures, 30.000001213 steady fps. Nine individual deadlines missed, worst by 6.390 ms. Final output arrived 2.179 ms before the ten-minute boundary. |
| Staged DMA HEVC → AV1 | Same 15 pictures repeated 40 times | 600 pictures, 29.999999689 steady fps, zero individual deadlines missed, 1,800 DMA completions and 600 host read fences. |
| ProRes 422 Standard → AV1 | Six 10-bit 4:2:2 pictures from each of two segments of the same recorded 4K mixer composite | Captured 11,093 and 11,676 bytes. Each segment retained six PTS, retired 24 DMA completions and 12 read fences, and matched the independent AV1 decode checks. These short functional replays have no sustained-rate measurement. |
| Fractional-motion tensor DSP | On-board HEVC luma filter oracle, three resident fractional phases | 2,286 windows accepted and retired, zero mismatches, 2,693 cycles. A separate ROM-backed ProRes check in the same image compared 12,441,600 output bytes. |

The PIO and DMA runs used 30 Hz target releases. Steady fps excludes the first 29 pictures and uses the interval between the first and last retained completions. Each deadline is the next 30 Hz release, including warm-up. Both archived decoders matched for the full length of each run. The JSON records hashes for the FPGA images, input or packet bundles, AV1 captures and decoded samples.

## Reproduce the capture checks

Run the checks from the repository root.

```sh
python3 benchmarks/agilex5/verify.py
python3 benchmarks/agilex5/verify.py --ffmpeg ffmpeg
```

The first command checks each compressed input access unit, reconstructs both full capture hashes by repeating the 33,602-byte physical output, and recomputes frame count, cadence, backlog and misses from the individual host completion times. The second decodes the 15-picture HEVC input and checks the UHD CRC for each picture. It then decodes the physical AV1 loop once each with dav1d and libaom, checking SHA-256 for every HD plane, each complete picture and the complete planar 8-bit 4:2:0 stream. [Per-picture manifest](fixtures/manifest.json)

The small HEVC input is an algorithmically generated lab fixture. Its AV1 partner is the first 15 pictures of the physical PIO capture. Each compressed timing file contains one signed integer per line, the host completion time in nanoseconds relative to the first scheduled release, in submission order. The ProRes records identify the source packets and captures by hash. The original mixer footage stays in the source lab.

For comparison with the original evidence, pass `--lab-work PATH` with the Agilex demo’s `work/` directory. That checks SHA-256 fingerprints of the complete bench receipts, original completion logs, fixture manifests and algorithm results. This option and the FFmpeg check are independent.

## RTL experiments

| Candidate | Measured boundary and result |
| --- | --- |
| Sparse HEVC inverse transform | Skipping zero taps reduced aggregated P-picture clocks through final DDR acknowledgement from 153,236,370 to 138,716,267 across the 12-picture textured replay (9.48%). |
| HEVC reference refill forwarding | With sparse transforms held fixed, forwarding the retiring AXI beat reduced that same total to 132,963,964 clocks (another 4.15%). All 23,465 AV1 bytes and both decoder hashes matched. In the isolated cache test, the same 2,456 windows and 2,783 AXI reads took 39,354 cycles versus 42,129, with eight expected errors and five drained aborts. |
| Paired ProRes run/level entropy decode | At a modeled 130.005 MHz codec clock, 200 MHz DDR interface, and 300 ns modeled read delay, the worst fenced output gap was 24.989331 ms across five gaps in six held-out pictures. The 10.7 µs margin is specific to that replay. A routed integrated design and a longer physical run are needed to establish 40 fps. |

Cycle savings apply at the named measurement boundary. The two HEVC comparisons use successive controls, so the second percentage applies to the already optimized design. Camera footage and the closed-loop encoder decisions determine block sparsity, cache behavior and output quality. [Per-experiment source hashes and measurements](native-captures.json)
