# Native DMA host source profiles

The [profile inventory](profiles.json) covers the authored kernel sources for the two-slot paced baseline, ProRes, AVC and HEVC at the tested or modeled geometries, and the 40 Hz stretch candidate. Each profile identifies the exact source files and the expected firmware digest where the bench archived one. Sources that are byte-identical share one file. [Native DMA evidence](../../../../../../benchmarks/hawkeye/README.md#native-payload-fit)

Use Python 3.11 or later to materialize a fresh Linux module source directory. Use the target host's kernel build tree when compiling the module.

```sh
python3 prepare.py p2-module "$MODULE_SOURCE"
make -C "$KERNEL_BUILD" M="$MODULE_SOURCE" modules
```

Add `--firmware "$FIRMWARE"` to verify and copy a matching local fixture. The expected installation name and digest are recorded in the inventory and archived profile provenance. The C sources marked GPL-2.0-only use the [included license text](../COPYING).

The historical `hevc-module` archive placed a binary fixture at the ABI header path. Its [C source](snapshots/hevc-module/hawkeye_native_diag.c) and [provenance](provenance/hevc-module.json) are preserved for reference. Use `p2-module` to prepare the checked HEVC 1080p module.

Use the matching whole-image build, routed timing receipt and bench authorization before loading a native diagnostic module. The [offline test entry points](../../../../tests/README.md) cover the pacing and cleanup logic without opening PCIe resources.
