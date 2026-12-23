# H output-ready timing candidate

This private fallback changes one RTL source from the H/view LPDDR4 build. The only functional use of the added flip-flop is the output-ready predicate. It samples the same BAR write bit and reset condition as the existing abort register on the same edge. The ready LUT is marked for retention. No clock, reset, protocol, counter, FIFO, encoder, or host interface changes are needed. The intent is to shorten routing from the abort register into the result FIFO enables. Mapping must confirm that the duplicate survived. Timing closure is untested, and this change does not target credit arithmetic.

Run `python3 -B stage.py PATH_TO_PRIVATE_RTL_COPY` on a fresh copy of `again/cad/H/view/rtl` under `fpv800/again`. Alternatively call `stage.patch(original_bytes)` and stage its result privately. The script pins the complete input and output SHA-256 of `dma_bench_wide.sv` and requires one occurrence of each replacement. See `ready.patch` for the diff.

## Verification

The Verilator simulation used the stalled LPDDR4 interface model, reordered completions, H P6, gain 1, motion price 5, AQ 15, and the first two native 854 × 480 inputs from scene 01. A key frame and an inter frame matched the prior H P6 RTL run at 1,182,743 and 1,325,348 simulated cycles respectively. Their 3,264 and 3,284 byte AV1 packets matched by combined stream hash. Both uncropped decoders matched all 974,848 simulated LAST bytes. The older full-transfer board fields inside `pair` refer to another codec build. This test compares the two short-transfer P6 models.

Nine directed fault outcomes and timings matched exactly. They cover the old transfer size, inter before key, first and last pad corruption, both ends of the guard, reset before inter, corrupted readback, and corrupted prior. The test checks the sampled duplicate and the original ready predicate every active clock. One additional run pulses abort after 512 issued DMA words, before completions arrive. It explicitly checks suppression on that edge and exits before drainage. No hardware run or timing claim follows from these simulations.

## Replay

From this subdirectory, run the following with the original local container and benchmark sources available.

```sh
sha256sum --check --quiet baseline.sha256
./build.sh
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
taskset --cpu-list 3 "$HOME/amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/python" -B check.py
```

The build checks all source hashes against the pinned baseline. Only the candidate requester RTL, testbench assertions and abort scenario differ. `verified.json` records the SHA-256 values of the ten freshly computed JSON reports alongside the pair details and separate abort evidence. `baseline.sha256` references the unchanged reports under `../H_p6/`. Raw media and compiled binaries are excluded from the retained results.
