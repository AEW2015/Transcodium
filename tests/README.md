# Quad RTL smoke test

Run the following command from the repository root.

```sh
tests/simulate.sh
```

The script uses Verilator, make, a C++ compiler, and Python 3. It was tested with Verilator 5.032. If Verilator is absent, the script can use the previously installed local image `cpnx-rtl-cosim:26.04`. The container has networking disabled and uses at most two CPUs and 4 GiB of RAM. Use `--host` or `--docker` to select a mode explicitly. The script does not pull images.

The test compiles the released `dma_bench_wide` module and actual quad encoder. It drives the requester interface with the synthetic 1920×1080 planar 4:2:0 frame and verifies split read completions, reordered return tags, write framing, backpressure, the completion fence, and all four tile records in the mixed-mode DMA result. The generated input has neutral padding to 1088 luma rows. The run uses no board, vendor IP, or recorded media.

Generated files are written to `build/sim/`. The input `input.tiled` contains 3,133,440 bytes in the DMA tile order. The result `result.envelopes` contains one 524,288-byte QPR8 envelope with frame ID `0x34567890ffff0000`. Build diagnostics and the run trace are in `build.log` and `sim.log`.

Use FFmpeg to assemble and decode the four outputs with the following command.

```sh
python3 host/validate.py build/sim/result.envelopes --frame-id 0x34567890ffff0000 --ffmpeg ffmpeg
```

You can also generate the synthetic DMA input independently.

```sh
mkdir -p build/sim
python3 tests/generate_input.py build/sim/input.tiled
```
