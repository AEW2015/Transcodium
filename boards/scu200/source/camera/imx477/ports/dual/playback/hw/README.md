# Full-length dual encoding from SCU200 LPDDR5

[Pilot and Event profile reference](../profiles/README.md) · [Drone 3 paired hardware replay](../DRONE3.md) · [Drone 2 tuning and comparison](../DRONE2.md) · [Original full-flight measurements](RESULTS.md) · [Capture or watch in Jupyter](../../../../camera-drone-lpddr.ipynb) · [Footage and checksums](media/README.md) · [Routed design and startup](ROUTED.md) · [Transport](transport/README.md) · [Simulation comparison](../README.md)

The dedicated **yuy8** image takes one packed 1920 × 1080 source frame per PCIe job. The host decodes each public source file and normalizes it to 30 fps from the beginning through EOF. Both hardware encoders see the same planar samples. The image has no J31 ports. Use the separate cam8 image for camera capture.

```text
Host YUYV → PCIe DMA → two LPDDR5 input slots → paced raster → I420 ┬→ AV1 ┐
                                                                  ├→ AV2 ├→ CPR8
                                                                  └→ raw ┘
Host parser ← PCIe DMA ← two LPDDR5 result slots ←───────────────────────┘
```

All 8,703 normalized frames across the four clips pass through LPDDR5 in a complete run. Keep the host connected. The hardware uses 16 MiB of rolling buffers and cannot replay a whole flight autonomously after disconnecting. A single uncompressed flight would take 5.12–12.86 GB. The AV1 and AV2 reference stores remain on chip.

The 187.5 MHz codec clock allows a new picture every 6,250,000 cycles. If DMA or either encoder takes longer, subsequent starts move later. The [adapter](rtl/cam8_yuy8.sv) checks the byte mask and exact 129,600-beat packet length. It retains the current word under backpressure. Software rejects missing or reordered tags, incorrect frame numbers, timing discontinuities, format changes and byte differences between the original padded frame and returned raw picture. The private CPR8 profile `0x80380880` selects adaptive AV2 Q128, with the AV1 key AC cutoff at 96. A failed AV2 anchor store triggers a new keyframe. The tuned design uses a separate replay ID of `0x80380980`. The fixed AV1 Event and AV2 Pilot build uses `0x80380a80`. Legacy camera clients reject all three replay profiles. Use `--expect-profile 0x80380980` to check a Drone 2 capture from its first returned frame.

## Capture on a configured board

Run from `boards/scu200/source/camera/imx477`. Use the camera notebook Python environment with NumPy, OpenCV, FFmpeg with libdav1d and libx264, the VMAF CLI and the checked AVM v1.0.0 decoder built by `codecs/av2/tools/build-avm.sh`. Use a new directory for each recording. Review defaults to Drone 3 in `build/ddr-playback/hardware-v3/flights`. Select Drone 2 for `hardware-v2/flights` or Drone 1 for `hardware/flights`. The commands below show Drone 1. See the [Drone 3 procedure](../DRONE3.md#reproduction) for the split profiles. Capture mode creates a timestamped run. Update the notebook's `runs` path to revisit that run.

```bash
set -e
P=ports/dual/playback
D="$PWD/build/ddr-playback"
python3 "$P/fetch.py" "$D/source"
for clip in freestyle coast rockies calvillo; do
    out="$D/hardware/flights/$clip"
    python3 "$P/hw/record.py" "$clip" "$out"
    python3 "$P/hw/score.py" "$out"
    python3 "$P/hw/preview.py" "$out"
done
```

After the previews finish, create a self-contained browser comparison with `python3 "$P/hw/watch.py" "$D/hardware/flights" "$D/hardware/flight-review.html"`. Choose a new output filename for each export. Select a flight and click either chart to seek the paired movie. The shortcuts jump to the selected motion windows, the final frame of the busiest AV2 second or the lowest AV2 score. The recorded four-flight folder occupies about 1.1 GiB. Each browser export adds about 42 MiB.

To add only [Stickbro’s freestyle flight](media/README.md#fpv-freestyle) to an earlier run, fetch the updated sources and use only `freestyle` in the loop. Choose `clips = ('freestyle',)` in the notebook for a single flight. Both `watch.py` and `summarize.py` take an optional `--clips` list after the output filename. Use `--clips freestyle coast rockies calvillo` for a browser review that opens on the tricks, or `--clips calvillo rockies coast` to revisit the three-flight baseline.

Use `--frames 3` with `record.py` in a separate directory to check a short prefix. Omit this option for a full run. Pass `--image PATH` to save the supplied PDI digest. The driver format and returned footer are verified independently. Capture leaves `AV01.ivf`, `AV02.ivf` and a `capture.json` with per-picture packet and pixel hashes. There is no saved raw movie. The [continuous scorer](tests/score.md) decodes the two IVF files and rebuilds the source at full resolution, then writes `results.json` and per-frame VMAF reports. The optional paired H.264 viewing copy, `preview.mp4`, uses the two verified decodes.

Bitrates count native packet headers and coded bytes at 30 fps. The preview and transport overheads are excluded. Peak over one second uses all sliding 30-picture windows. VMAF uses vmaf_v0.6.1 on the visible 1920 × 1080 image. The host latency starts at the successful submission ioctl and ends when the diagnostic result is reaped. It includes any waiting behind the other queued frame. The two encoder timestamps start at acceptance of the first planar word and end at the first or last entropy byte. Both timings exclude scoring, preview and display.

## Build the hardware image

Use the full Git history for the pinned camera detail and adaptive sources. See the [simulation staging instructions](../README.md) for dependencies. Generate the fixed AV1 assets with `ports/assets.sh` if absent. Use empty output paths.

```bash
set -e
P=ports/dual/playback
D="$PWD/build/ddr-playback"
export SCU200_AV1_FIXED_ASSETS="$PWD/build/dual-assets"
bash "$P/sim/stage.sh" "$D/detail"
CAM8_DRONE_ADAPTIVE=1 CAM8_DRONE=128 CAM8_AV1_CUTOFF=96 \
    bash "$P/sim/build.sh" "$D/detail" "$D/adapt/q128"
B="$D/hardware/build"
python3 "$P/hw/vivado/stage.py" "$D/adapt/q128/probe" "$B"
bash "$P/hw/tests/build.sh" "$B" "$D/hardware/test"
bash "$P/hw/transport/test.sh"
(cd "$B" && bash vivado/build.sh route 2)
python3 ../../vivado/check_routed_reports.py "$B/route/codec"
(cd "$B/route/codec" && sha256sum -c codec_shell.sha256)
```

Use Verilator 5 with a C++ compiler for the simulation steps and Vivado 2026.2 with the SCU200 Rev B preset for the physical build. On the Geto container installation substitute the following command for the Vivado step.

```bash
FPGA_OUTPUT="$B" FPGA_VIVADO_NO_CONTAINER_PRELOAD=1 \
    FPGA_CONTAINER_MEMORY_GIB=14 FPGA_CONTAINER_CPUS=6 \
    "$HOME/amd-docker/scu200/run.sh" scu200 bash vivado/build.sh route 2
```

The staging script copies the shared queued PCIe and physical memory shell into the build area and checks its known integration points. It uses the SCU200 device xcsu200p-sbva1024-2-e, Gen3 ×4 PCIe, a 125 MHz endpoint and the S0 LPDDR5 aperture. From the staged directory, check the staged sources against [the routed manifest](vivado/routed.sha256). The board build produces `route/codec/codec_shell.pdi` only after the routed design checks. Review reports before programming. After switching from cam8, cold power-cycle the idle SCU200 and load yuy8 first as described in [Board startup](ROUTED.md#board-startup). Use the bench's volatile JTAG procedure on an idle board, verify DONE and BAR0, and bind the [Linux driver](../../../../../../host). Programming changes the active interface from the camera to replay. No flash write is needed.

## Offline checks

```bash
(cd "$P/hw" && python3 -B -m unittest media.test_full_clips)
python3 -B "$P/hw/transport/test_replay.py"
python3 -B "$P/hw/tests/score_check.py"
```

The last check uses two existing short simulation fixtures. To compare the staged RTL against the same AXI simulation after running the original study, run the following from the camera directory.

```bash
testdir="$D/hardware/test"
"$testdir/test-yuy8" "$D/benchmark/inputs/coast-slow/playback.yuyv" \
    "$testdir/sample.bin" 9 > "$testdir/sizes.txt"
python3 "$P/hw/tests/check.py" "$testdir" "$D/adapt30/q128/coast-slow"
```

This compares all nine raw pictures and both sets of native packets under randomized stalls. The final three pictures form a key and two inter frames. The testbench models the camera FIFO. The separate queue test models the PCIe root, DDR and codec.

To test the hardware against the simulation results from five freshly initialized windows, use `python3 "$P/hw/tests/match.py" "$D/hardware/matches"`. This submits 150 additional pictures to a configured, idle yuy8 endpoint. It checks the source and packed-frame digests, every raw pixel, both IVF files and the queue completions. It does not modify the full-flight recordings.

After scoring all four flights, `python3 "$P/hw/summarize.py" "$D/hardware/flights" "$D/hardware/summary.csv"` produces a table of whole-flight and motion-window measurements. The four-second windows in this CSV retain prior frames from the uninterrupted flight, including prediction and quality metric history. The separate 30-frame simulation matches above start with fresh keyframes.
