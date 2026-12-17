# Reproducing the AV2 Pilot experiments

Use the SCU200-AV1-AV2-drone checkout. Start in `boards/scu200/source/camera/imx477/ports/dual/playback`. The scripts use this checkout's camera tools, independent profile simulation, AV1 fixed assets, and public media identified in `clips.json`. For a copy of this folder from the archive, put it under `profiles/pilot`.

Follow the reproduction section in `DRONE3.md` through generation of the five 30-picture Event/Pilot controls. No board access is needed to repeat the quantizer or latency experiments. The separate hardware screen requires the saved full Drone 2 and Drone 3 runs. The original trials used Verilator 5.020, AVM 1.0.0, the camera notebook Python with NumPy, FFmpeg with libvmaf v0.6.1 and v1.0.16_3d0h models, and Pillow with lossless WebP for the viewer. Supply a new work directory each time.

```bash
set -euo pipefail
D=$(realpath ../../../build/ddr-playback)
export SCU200_AV1_FIXED_ASSETS=$(realpath ../../../build/dual-assets)
export OPENBLAS_NUM_THREADS=1
F="$D/hardware-v3/independent"
CTL="$D/hardware-v3/controls"
if [ -d "$CTL/candidate" ]; then CTL="$CTL/candidate"; fi
P=profiles/pilot
W=$(mktemp -d "$D/pilot-study-XXXXXXXX")
B="$W/solo"
Z="$W/extra"
O="$W/results"
mkdir -p "$O"
python3 -B "$P/stage.py" "$F" "$B" > "$O/rtl.sha256"
python3 -B "$P/balance.py" "$F" "$Z" > "$O/balance.sha256"
cmp "$P/rtl.sha256" "$O/rtl.sha256"
cmp "$P/balance.sha256" "$O/balance.sha256"
(cd "$B" && bash compile.sh)
(cd "$Z" && bash compile.sh)
bash "$P/sweep.sh" "$B" "$D/benchmark/inputs" "$CTL" "$O/runs" 8
bash "$P/trick.sh" "$B" "$F" "$D" "$O/runs"
bash "$P/balance.sh" "$Z" "$D/benchmark/inputs" "$CTL" "$O/runs" "$B"
python3 -B "$P/check_uv.py" "$B" "$D/benchmark/inputs" "$O/runs"
python3 -B "$P/rescore.py" "$B" "$D/benchmark/inputs" "$O/runs"
python3 -B "$P/display.py" "$B" "$D/benchmark/inputs" "$O"
python3 -B "$P/summary.py" "$O"
cmp "$P/summary.csv" "$O/summary.csv"
cmp "$P/frames.csv" "$O/frames.csv"
python3 -B "$P/viewer.py" "$O"
```

Each compile command can also run in the SCU200 toolchain container. This host used the following for B and Z with no hardware passed through. The host's system Python had Pillow for the viewer.

```bash
for build in "$B" "$Z"; do
    docker run --rm --network none --memory 1400m --cpus 1.5 \
        --user "$(id -u):$(id -g)" -v "$build:/work" --workdir /work \
        --entrypoint /bin/bash scu200-fpga:2026.2 compile.sh
done
```

To regenerate the retrospective hardware analysis and queue model, run the following once on saved flights.

```bash
python3 -B "$P/screen.py" "$D" "$O/screen.csv" --controls "$CTL"
cmp "$P/screen.csv" "$O/screen.csv"
```

The staged source digests cover the compile script, test bench, generated configuration and RTL. The post-build manifest checks each simulator. The two stages use one-byte AV1 placeholders. Only the AV2 packets are video. The simulator validates AXI reads, the padded raw return and the frame deadline. It compares baseline AV2 packet hashes to paired runs. Each IVF is decoded twice, first for the original scoring pass and then to verify the reconstructed hash and measure VMAF v1. The UV check additionally decodes the three new chroma-offset variants and compares every visible color sample to the expected block prediction plus reconstructed DC. Its checks assume the isolated inter pictures in these six excerpts. Extending them to longer sequences needs the pressure state on consecutive inters.

Open `color.html` locally to see the fourth picture from each window. The viewer tests lossless RGB round trips. Rows in `frames.csv` describe the AV2 native packets, decoded luma hashes, source-relative squared chroma errors and times in 187.5 MHz cycles. The restored display rows deliberately reuse the half-saturation packets. The sequence and frame header overlay in `chroma.py` applies only to this private test process. A deployed variant would also need a new configuration ID, packetizer selection and regression tests on the actual paired hardware.
