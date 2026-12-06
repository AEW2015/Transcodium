# Restricted UHD HEVC → 1080p AV1

Run a joined SystemVerilog transcoder against the compressed input and AV1 bytes captured in the Agilex 5 benchmark. A restricted HEVC Main decoder emits progressive 3840×2160 8-bit planar 4:2:0 pixels, a rounded 2×2 box filter halves each plane, and a fixed-qindex 60 AV1 encoder produces 1920×1080 Main 8-bit 4:2:0. The five synthetic patterns each use a three-picture IDR/P/P GOP. The HEVC frontend admits specific parameter sets, restricted spatial CTU32 reconstruction and zero-motion references. The AV1 encoder uses DC per 64×64 region and emits key/inter/inter GOPs. [Fixture and hardware evidence](../../benchmarks/agilex5/README.md)

## Run

Use Python 3, Verilator 5, Make, a C++17 compiler and FFmpeg with the native HEVC, libdav1d and libaom-av1 decoders. From the repository root run

```sh
python3 loadouts/agilex5-hevc-av1/replay.py
```

The default replay introduces reproducible ingress, output and memory stalls. Use `--no-stalls` to exercise continuous handshakes. Use `--save-obu verified.obu` to keep the elementary stream. The runner accepts `--verilator` and `--ffmpeg` for alternate executable paths and uses temporary space for the simulator and decoded pictures.

Both modes reproduce all 33,602 bytes of the captured AV1 stream across 15 pictures.

The harness validates each accepted UHD pixel against FFmpeg's HEVC output and each scaled sample against an independent integer box filter. A previous-picture surface becomes available to P pictures after successful completion. The runner then compares the newly generated stream byte for byte with the board capture and checks every AV1 frame’s reconstructed I420 against the archived digest. It independently decodes the emitted stream with dav1d and libaom and compares both with the RTL reconstruction.

## Implementation boundary

This single-clock simulation covers compressed ingress through encoded output with a behavioral previous-picture memory. Its cycle counts refer to that boundary. PCIe enumeration, DMA, physical DDR and routed clock frequency belong to the [Agilex 5 board package](../../boards/agilex5/README.md). Texture, motion, coding tools and bitrate beyond this fixture require additional qualification.

The runner compiles `uhd_transcode` and its dependencies directly from the Quartus project. It uses the board's `SPATIAL_CTU=1` and `PLANAR_BYTES=8` settings. Each decoder transfer carries eight samples and each scaler-to-encoder transfer carries two. The testbench serves the decoder's requested address from the last committed reference picture. [Board codec instance](../../boards/agilex5/quartus/design/codec/uhd_ddr_transcode.sv)
