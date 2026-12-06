# Restricted UHD HEVC → 1080p AV1

Run a joined SystemVerilog transcoder against the compressed input and AV1 bytes captured in the Agilex 5 benchmark. A restricted HEVC Main decoder emits progressive 3840×2160 8-bit planar 4:2:0 pixels, a rounded 2×2 box filter halves each plane, and a fixed-qindex 60 AV1 encoder produces 1920×1080 Main 8-bit 4:2:0. The five synthetic patterns each use a three-picture IDR/P/P GOP. The HEVC frontend admits specific parameter sets, restricted spatial CTU32 reconstruction and zero-motion references. The AV1 encoder uses DC per 64×64 region and emits key/inter/inter GOPs. [Fixture and hardware evidence](../../benchmarks/agilex5/README.md)

## Run

Use Python 3, Verilator 5, Make, a C++17 compiler and FFmpeg with the native HEVC, libdav1d and libaom-av1 decoders. From the repository root run

```sh
python3 loadouts/agilex5-hevc-av1/replay.py
```

The default replay introduces reproducible ingress, output and memory stalls. Use `--no-stalls` to exercise continuous handshakes. Use `--save-obu verified.obu` to keep the elementary stream. The runner accepts `--verilator` and `--ffmpeg` for alternate executable paths and uses temporary space for the simulator and decoded pictures.

The harness validates each accepted UHD pixel against FFmpeg's HEVC output and each scaled sample against an independent integer box filter. A previous-picture surface becomes available to P pictures after successful completion. The runner then compares the newly generated stream byte for byte with the board capture and checks every AV1 frame’s reconstructed I420 against the archived digest. It independently decodes the emitted stream with dav1d and libaom and compares both with the RTL reconstruction.

Verilator 5.020 and FFmpeg n9.0.2-17-g2a571b6068 reproduced **15 pictures and all 33,602 board bytes** in both modes. Worst modeled picture completion took 3,604,143 clocks with stalls and 3,601,011 clocks with continuous handshakes. The AV1 SHA-256 was `61033760b4d4f49f31816fa01d0040de0135f9125f5308a45a27beb4bc30fa27` and the reconstructed I420 SHA-256 was `7f7e17f9613c55fd08dcf715d5a9d38b56a10bdb4fe9f322e9eb887c786de25c`.

## Implementation boundary

This single-clock simulation covers compressed ingress through encoded output with a behavioral previous-picture memory. Its cycle counts refer to that boundary. PCIe enumeration, DMA, physical DDR and routed clock frequency belong to the [Agilex 5 board package](../../boards/agilex5/README.md). Texture, motion, coding tools and bitrate beyond this fixture require additional qualification.

The seven local RTL files and three shared board RTL files match the design-source hashes in the original Agilex 5 `work/integration/spatial-surfaces-final/result.json` record. The local variant uses a 32-bit decoded-pixel beat and one-byte scaler/encoder interface. The current board project also contains wider and newer implementations. The runner selects the archived variant explicitly and reuses the identical Annex B parser, CABAC table include and AV1 tile range writer from the board sources. The C++ harness adapts the lab’s `sim/integration/uhd_transcode_tb.cpp` to the recorded streams and the standard-library-only Python driver.
