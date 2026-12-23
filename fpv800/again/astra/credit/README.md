# H PCIe credit register preservation

The H/ready Synplify report in `H/build/map_ready/certuspro-nx/impl/dma_bench_wide/dma_bench_wide.srr` records FA113 pipelining the `un1_credit_spent` increment and MF169 pushing `credit_spent[11:0]` into it. This happened with global retiming off and arithmetic pipelining on. The H/credit candidate asks synthesis to preserve the 12-bit counter and its output net. It leaves the other credit registers, increment, enable, reset, comparison, and timing constraints untouched. Check the mapped counter structure and routed timing separately.

Call `stage.patch(original_bytes)` or run `python3 -B stage.py PATH_TO_PRIVATE_RTL_COPY` on a fresh copy of `again/cad/H/ready/rtl` under `fpv800/again`. The script pins the input and output SHA-256 of `dma_bench_wide.sv`. See `credit.patch` for the entire change.

## Simulation

The source check in `audit.py` reverses the single declaration change and requires byte identity. It verifies that the original and candidate Verilator input manifests differ only in this RTL file. It also compares every result against the H/ready replay after accounting for changed executable and source hashes.

The H P6 requester and stalled memory simulation sent one key and one inter frame from scene 01 at native 854 × 480. The AV1 stream, simulated timings, and DDR observations matched. Both uncropped decoders matched all 974,848 bytes of simulated LAST writes. The two transfers took 1,182,743 and 1,325,348 simulation cycles and emitted 3,264 and 3,284 bytes. The original full-length board fields in the pair record concern a different codec build.

Nine fault traces also matched, covering transfer size, inter before key, both pad ends, both guard ends, reset before inter, bad DDR readback, and corrupt DDR prior. A separate abort test checked ready suppression with 512 words issued and none returned. That test exits immediately after observing the abort edge, before drainage.

## Replay

```sh
sha256sum --check --quiet baseline.sha256
./build.sh
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
taskset --cpu-list 3 "$HOME/amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/python" -B check.py
python3 -B audit.py
```

Run from this subdirectory with the existing local simulation container and source files. The retained evidence excludes compiled binaries and media. RTL simulation establishes neither mapped register placement nor hardware timing closure.
