# A • Native I420 with on-chip encoder state

This build starts at Transcodium commit `6086809`. It keeps one intra AV1 stream and removes both scalers and the three other streams from the synthesis list. A 16-block circular store holds incoming 16×16 luma blocks and chroma means. The reconstruction loop stores north and west edge sums for DC prediction. It has no temporal reference picture and needs no external memory for the encoder. PCIe still transports input and returned packets through host memory. The host wraps each entropy tile in AV1 OBUs.

The input is native planar 8-bit 4:2:0 at 640×360, 854×480, 960×540, 1280×720 or 1920×1080. Round each coded axis up to the next multiple of 64, pad with 128 and crop at the origin after decode. The host transforms the layout to 16×16 Morton order within each 64×64 superblock. No resizing takes place on the FPGA.

## Rate and timing

A frame descriptor selects the size and 30, 24, 20 or 15 frames/s. The frame ID packs the size index into bits 58–56 and the frame rate index into bits 60–59, both in the order above. Bits 63–61 must be zero. The lower 56 bits carry the caller's identity. The bitstream uses Q index 160. The tile target is `floor(100000/fps) - 83` bytes. This reserves space for the AV1 header and entropy already in flight. The encoder accumulates the target per block in 1/1024 byte units and raises the coefficient threshold once per 16 bytes of excess. It suppresses additional coefficients after reaching the tile target. Remaining syntax and previously queued data still cost bytes. Test the achieved rate from complete OBUs, including headers, on the source timeline.

The codec simulation reports elapsed cycles in the 83⅓ MHz domain, from first offered input word through the final accepted entropy byte. It models a ready consumer with no PCIe or host delay. The second simulation includes the original 250 MHz requester, clock crossings, envelope, credit returns, mixed completion order, output stalls and final read fence. A PCIe transaction always transfers 3,133,440 bytes in and 524,288 bytes out. At 30 fps these transfers carry 94.0032 MB/s and 15.72864 MB/s of PCIe data, respectively, including padding and excluding PCIe packet overhead. Short rasters leave a long transport tail. The ingress verifies those words are neutral before certifying a frame. This increases latency compared with the codec-only simulation.

## Reproduction

Run the following in this directory on Geto. The Verilator build uses the existing offline `cpnx-rtl-cosim:26.04` image. Generated sources, private wrappers, build products and test data stay in `build/`. `sim.sh` first stages the codec. `requester.sh` and `map.sh` also stage the board integration. Run the staging steps serially in a given checkout.

```bash
./sim.sh
python3 -B encode.py ../work/01-360p30-30.i420 640 360 30 build/example
./requester.sh
python3 -B check_dma.py >build/dma.log 2>&1
python3 -B tests_adapter.py
python3 -B test_faults.py >build/faults.log 2>&1
```

The source file in the example comes from the parent sweep. `encode.py` writes a native OBU stream, a per-frame CSV and debug tiles. Each tile record starts with three 32-bit little-endian integers giving tile bytes, elapsed cycles and cycle of first byte. `check_dma.py` generates its own fixtures. The simulation compiles `pilot_scaler.sv` solely to obtain the SP512K simulation model. Neither scaler is instantiated. The synthesis manifest excludes that file.

Nine successive requests covered all sizes and four frame rates, with byte-for-byte OBU parity against the corresponding codec-only run. Four malformed-input simulations detected the requester error bit before a successful result. Tests terminated at the first fault. Partial writes are possible, and error recovery was outside this test. The host adapter also checks malformed response fields and transport padding.

The FPGA top is `bridge_top_x4` targeting LFCPNX-100-9LFG672I. Use a fresh output for each map or route. `MAP_Z` can point to a different local staging directory with the matching generated wrappers.

```bash
./map.sh map
build/staged/fpga/route.sh build/map build/route --seed 5 --docker lattice-radiant-2026.1:latest --license-file "$HOME/lattice/lic.dat"
```

The original timing script tests an absolute coverage percentage derived from the larger quad. If that is the sole failure, compare the exact uncovered paths to the archived quad using the review tool before DRC. The following commands rerun expanded STA, retaining the first report, and perform the explicit path and corner audit. Run `finish.sh` only for a routed candidate without a bitstream. It checks the audit before DRC and bit generation. These commands do not program devices.

```bash
./expand_sta.sh build/route
python3 -B ../review/audit.py build/route --map build/map --before-drc
./finish.sh build/map build/route
```

Use only the normal unsplit LPC7_FRAME ioctl with this image. `lpc7a.py` packs and parses this profile. The FPGA rejects pilot metadata and split mode. A unique profile marker, frame ID, lane flags, Q, record count, byte lengths, trailer and padding are verified before publishing an OBU. The original PCIe shell still contains some unused pilot logic.

## Physical implementation

The single-stream build used 21,916 LUT4s, 15,011 registers, 23 EBRs, one LRAM, 76.5 equivalent 18×18 multipliers and 16 ACC54 blocks. Seed 5 routed into 23,801 slices. The final timing reports for the 250 MHz DMA and 83⅓ MHz codec clocks gave the following worst slack across the design.

| Seed | Setup at 100 °C | Setup at −40 °C | Hold at −40 °C | Result |
|---|---:|---:|---:|---|
| 5 | +0.056 ns | +0.117 ns | +0.017 ns | Passed STA and DRC, used for all A board tests |
| 8 | −0.080 ns | +0.035 ns | +0.026 ns | Four failing hot setup endpoints, stopped before DRC |

Both routes retained the original constraints. For seed 5, coverage was 99.9904%. The ten uncovered physical terminals are the existing reset and LED connections. The report separates two clear pins that the quad report grouped together. The control endpoint checks and comparison to the prior PCIe shell are migration checks only. Radiant ignored 124 `async_reg` attributes and the audit cannot establish a metastability failure rate. The original placement and routing clients detached while their containers continued. The saved `par.log` for each route is the complete container output, also retained as `recovered.log`. The final STA runs used the same routed UDB files.

## Board and camera verification

`experiments/board-parity.json` checks every packet from the main replay groups and the five fresh camera runs. The first one-second samples include 16 videos and a camera recording at each setting. They cover all five sizes at 30 fps and the two smallest at 15, 20 and 24 fps. A second three-second sample covers the 16 videos at 360p30 and 480p30. The fresh camera captures contain 90 frames per size. Replaying their selected pictures from the retained camera files through the RTL model reproduces the host-prepared native input hashes, per-frame lengths and complete AV1 bytes. All 7,886 packets in 224 traces matched.

The five camera traces each had 60 full one-second windows ending at packet completion times. All 300 windows exceeded 100,000 bytes. The largest held 102,226 bytes at 720p, even though the largest individual packet was only 3,302 bytes. A window can contain 31 packets. A strict 800 kb/s link requires pacing and queues any excess. The parent analysis models serialization separately.

After both routes, board tests and camera captures have completed, regenerate the local summaries with the commands below. Seed 8 uses the same map, `--seed 8`, `build/route8` and the expanded STA command above.

```bash
python3 -B summary.py
py="$HOME/amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/python"
"$py" -B live_parity.py
python3 -B board_parity.py
```

## Quantizer experiment

`experiments/quant.csv` contains a separate, short RTL experiment. Every probe uses the first three 360p frames of each of the 16 continuous-edition videos, decodes with dav1d and upscales to 1080p using bicubic interpolation. The reference is the matching source. The metrics use VMAF v0.6.1 and float SSIM. Each row below averages the 16 clips equally. This sample is too short for a rolling one-second cap test.

| AV1 qindex | kb/s | VMAF | SSIM |
|---:|---:|---:|---:|
| 160 | 766.50 | 2.25 | 0.7217 |
| 190 | 729.30 | 3.60 | 0.7249 |
| 210 | 660.95 | 4.89 | 0.7246 |
| 224 | 569.14 | 5.31 | 0.7202 |
| 240 | 432.49 | 4.68 | 0.6941 |

Coarser quantizers redistributed spending, sometimes improving VMAF while leaving a large fraction of the budget unused. The tested board image retains Q160 for comparison with the temporal design. The trial variants alter the quantization and inverse-quantization constants, chroma lookup and signaled qindex. Q values above 120 use the same initial probability family. All other controls are unchanged.

```bash
./quant_search.sh
"$HOME/amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/python" -B quant_search.py --frames 3 --scenes $(seq -w 1 16) >experiments/quant.csv
```


The same three-frame probe at 540p30 is in `experiments/quant540.csv`. Both screens have byte-identical padded I420 outputs from dav1d and libaom. See `experiments/quant-hashes.csv` for packet, model and decoded hashes. Each Q160 packet train is a prefix of the main 30-frame run.

| AV1 qindex | kb/s | VMAF | SSIM |
|---:|---:|---:|---:|
| 160 | 790.01 | 2.83 | 0.6930 |
| 190 | 776.92 | 3.61 | 0.7064 |
| 210 | 763.89 | 5.76 | 0.7058 |
| 224 | 731.03 | 7.68 | 0.7109 |
| 240 | 654.95 | 8.78 | 0.7186 |

The follow-up 30-frame sample of Q240 at 540p uses the same 17 host-prepared inputs, two decoders and downstream metrics as the main 30 fps sweep. This is a separate RTL simulation. It is not enabled in the routed design. The trial uses the simulator's coarse-mode control value of 160 to select the rebuilt hardware's Q240 tables, then signals 240 in the header.

```bash
py="$HOME/amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/python"
"$py" -B quant_search.py --height 540 --frames 3 --scenes $(seq -w 1 16) >experiments/quant540.csv
"$py" -B verify_quant.py >experiments/quant-hashes.csv
"$py" -B quant_trial.py --height 540 --q 240
"$py" -B ../score.py --group q240 -j 2
```

Across the 16 video excerpts, the 30-frame follow-up raised mean VMAF from 4.02 to 9.49 and float SSIM from 0.6822 to 0.7082. Average AV1 payload fell from 787.11 to 672.03 kb/s. With the common recognition tests, both settings preserved 2/65 source detections and 1/556 source words. Matched source tracks fell from 56/2,479 to 50/2,479. The separate camera replay improved from 6.86 to 28.35 VMAF and from 4/198 to 23/198 matched tracks. These measurements provide little evidence for replacing the board profile on the strength of VMAF alone.
