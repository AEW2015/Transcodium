# Agilex 5 E-Series 065B Modular ES transcoder

The physical codec runs used **engineering-sample kit `MK-A5E065BB32AES1`, device `A5ED065BB32AE6SR0`**, the GTS PCIe Gen3 ×4 endpoint and fabric DDR4 Bank 2B. The production Modular kit has a different FPGA ordering code and board project. Match the silicon, memory pinout, IP and clocks before porting a loadout. [Platform survey](../../docs/platforms.md) · [Altera ES kit](https://www.altera.com/products/devkit/po-3001/agilex-5-fpga-and-soc-e-series-modular-development-kit-es)

Linux supplies compressed access units and timestamps. The FPGA decodes, downsizes UHD to HD, encodes restricted 8-bit 4:2:0 AV1 and returns the compressed picture. The HEVC endurance input contains five synthetic IDR/P/P patterns. ProRes 422 Standard used 10-bit 4:2:2 pictures from two six-picture camera-derived segments. The tensor HEVC interpolation check exercised a separate physical image. The results table identifies the tested FPGA images and the workloads used to measure them. [Physical and simulated results](../../benchmarks/agilex5/README.md)

## Replay from this repository

The first command checks the compressed input and captured output for one 15-picture synthetic loop. The second checks the decoded pictures with FFmpeg’s HEVC decoder and both the dav1d and libaom AV1 decoders.

```sh
python3 benchmarks/agilex5/verify.py
python3 benchmarks/agilex5/verify.py --ffmpeg ffmpeg
```

The board ProRes coefficient decoder and the standalone HEVC reference reader each have a synthetic, self-checking Verilator regression. The HEVC interpolation regression compares the scalar implementation and both simulated tensor configurations to the same arithmetic oracle. The tensor directory includes the Quartus commands to generate the native IP for this ES device. [ProRes coefficient decoder](../../codecs/prores/README.md) · [HEVC reference reader](../../codecs/hevc/reference-window/README.md) · [Agilex 5 tensor filters](../../rtl/vendor/agilex5/README.md)

To regenerate the 15 pictures from compressed input, run the joined HEVC decoder, 2:1 scaler and restricted AV1 encoder in Verilator. It checks every UHD and HD sample and compares the emitted bytes with the physical loop. [Joined RTL loadout](../../loadouts/agilex5-hevc-av1/README.md)

```sh
python3 loadouts/agilex5-hevc-av1/replay.py
```

## Build and capture on a matching bench

The Quartus recipe assembles the ES project in a separate build directory. The project guide lists the inputs, generation commands and Quartus version for the GTS endpoint and Bank 2B DDR4. The codec RTL is shared with the offline replay. [Quartus project guide](quartus/README.md)

The Linux PIO client is the source used for the lab's HEVC captures. It probes the codec BAR signature and ABI, posts each compressed access unit and checks sequence, PTS, output byte count and termination. To exercise all eight combinations of pacing, host profiling and idle polling with a mock transport and clock, run `python3 boards/agilex5/host/pio_pacing_test.py`.

For a **physical HEVC PIO replay**, first configure the matching image, enable its PCI function and select its accessible BAR0 in `AGILEX5_RESOURCE0`. Use a fresh output directory. These commands submit the synthetic input to the configured codec and compare its compressed output byte for byte with the earlier board capture.

```sh
capture_dir=$(mktemp -d)
cc -std=c11 -O2 -Wall -Wextra -Werror boards/agilex5/host/codec_pio_capture.c -o "$capture_dir/capture"
python3 -c 'import json; print(*(f["input_bytes"] for f in json.load(open("benchmarks/agilex5/fixtures/manifest.json"))["frames"]), sep="\n")' > "$capture_dir/lengths.txt"
"$capture_dir/capture" --pace-30 --profile "${AGILEX5_RESOURCE0:?set the codec BAR0 path}" \
  benchmarks/agilex5/fixtures/spatial-15.hevc "$capture_dir/lengths.txt" \
  "$capture_dir/output.obu" "$capture_dir/completions.csv"
cmp "$capture_dir/output.obu" benchmarks/agilex5/fixtures/spatial-15.obu
```

The separate staged DMA tests used matched Linux drivers and image revisions. The benchmark table records the measured cadence and image identifiers.

The next bench run qualifies a fresh fit and extends the staged DMA and ProRes controls at a declared cadence and deadline. [Agilex 5 qualification plan](../../docs/roadmap.md#agilex-5-modular-es)

## Area and timing of the six-picture ProRes image

The native V4 image used Quartus Prime Pro 26.3 build 114 and preliminary ES timing models. Counts include the fitted PCIe and DDR shell. The FPGA image SHA-256 is `c8c779ccc76bb9b1ccb23c980cbf8529b9af46df1099f13ec2d9501b72d21f9f`. Both camera replay receipts identify this image.

| Fitted quantity | Used / device total |
| --- | ---: |
| Adaptive logic modules | 36,636 / 222,400 |
| Dedicated logic registers | 62,273 used |
| RAM blocks | 283 / 1,611 |
| DSP blocks | 36 / 846 |
| GTS transceiver channels | 4 / 24 |

The 100 MHz codec clock had +0.333 ns setup and +0.032 ns hold slack. The PCIe core clock had +0.003 ns setup slack. These margins describe the archived V4 placement. A new fit needs its own timing report. [Historical hardware results](../../benchmarks/agilex5/README.md)
