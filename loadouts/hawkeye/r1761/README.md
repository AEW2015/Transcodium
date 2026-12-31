# HawkEye H.265 R1761 engineering beta 3

**For supervised testing on a prepared HawkEye host.** This snapshot targets the Arria 10 10AX048E4F29E3SG, seed 37, PCIe Gen3 ×1 and SRAM programming only. Use the [release assets](https://github.com/AEW2015/Transcodium/releases/tag/v0.1.0-beta.3) with this directory. The sibling `beta/` directory is historical V11d. Its driver, SVF, scripts, media references and image are incompatible with R1761.

The FPGA decodes 3840 × 2160 ProRes 422 LT, downsizes the picture and encodes 1920 × 1080 HEVC. The host prepares compressed packets, queues work and verifies returns. The [hardware results](results/README.md) cover 1,035 unique pictures and a 2,070-picture mixed replay at **287.14 capture FPS**. File I/O, muxing and quality analysis are outside the capture timer. Sustained 300 FPS, x265 parity and independent cold repetition remain open.

## Review the evidence offline

Run these commands from this directory with Python 3.9 or later.

```sh
python3 -IB fpga/prepare.py
(cd driver && sha256sum -c SHA256SUMS)
(cd results && sha256sum -c SHA256SUMS && python3 -IB verify.py)
python3 -B -m unittest discover -s tests
```

The FPGA project uses the historical name `hawkeye_prores_av1_fit`. The exported QSF relocates nine external paths. Seven IP parameter files are included. See [the project manifest](fpga/build.json) for external hashes. Generating the IP requires the corresponding Quartus tools and licensed vendor synchronizers. The routed image used the two placement assignments embedded in the QSF. Any rebuild needs new timing, identity and hardware checks.

## Qualification and operator limits

- Numerical route minima in ns were setup +0.293, hold +0.014, recovery +0.224, removal +0.120 and pulse +0.121. TNS was zero. Hold missed the internal +0.025 ns goal. The legacy inventory checker exited 1 because DDR ready fanout changed. Supplemental review covered this exact route with the documented PCIe PERST exception. The driver retains M6_QUALIFIED=0.
- The package targets kernel `5.14.0-687.65.1.el9_8.x86_64` and the specific driver build ID in [the identity module](hawkeye/_identity.py). The build manifest records the tested module hash. The release supplies [GPL driver source](driver/) only. Rebuilding can change the build ID. Keep the identity checks enabled and validate a new pairing before use. The tested source retains the historical driver version string beta.2.
- An operator must verify board ownership, idle and retired DMA, matching live and cached PCI identifiers, BARs, link, clocks, both DDR banks and the image/driver pairing before testing. Stop on stale identity. Never substitute the older flash image or run automatic recovery. The snapshot grants no permissions.
- The Python wheel exposes the paired driver API. Use a clean environment with that wheel and the [example notebook](examples/HawkEye.ipynb). Defaults check status and a sample without submitting DMA. The file API needs an operator-prepared sample installation and matched reference hashes. The benchmark used a separate preloaded engineering harness. Its results do not qualify the notebook or arbitrary input files. Source movies, private host setup, flash programming and general installation support are outside this preview.
