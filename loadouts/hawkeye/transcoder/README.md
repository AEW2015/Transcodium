# HawkEye development sources

This tree preserves the authored lab RTL, testbenches, fixture generators, host helpers and project staging scripts for the HawkEye transcoder. The board-ready source recipes are under [Quartus projects](../quartus/README.md). The [replay and regression entry points](../tests/README.md) work with repository-relative sources and explicit fixture or project inputs.

The experimental stage and receipt scripts refer to generated `build/hawkeye-*` outputs and, for some routes, a local source donor or a previously staged project. Use the script’s CLI to supply those inputs. The starter-board source is available through the [Arria 10 HawkEye board submodule](../../../boards/arria10-hawkeye-20g-48). [Hardware evidence](../../../benchmarks/hawkeye/README.md)

The historical farm campaign expects its original clock, SRAM and fixture archives, the operator's isolated Quartus launcher, and `HAWKEYE_FARM_HOST` as the SSH destination. Set `HAWKEYE_LAB_WORKTREE` if the archive has a separate board checkout. The archived grant installers require the local account explicitly. Use the [portable board tools](../tests/board/README.md) for a replay with locally supplied cable, PCIe and image inputs.

Native DMA C sources with `GPL-2.0-only` tags use the [included GPL license](bench/native_dma/COPYING). The [native host profiles](bench/native_dma/profiles/README.md) preserve the source hashes from the fixed-format and paced host experiments.
