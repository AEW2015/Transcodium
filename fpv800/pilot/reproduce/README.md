# Rebuilding the two 800 kb/s AV1 encoders

Run this from the root of the `certuspro-av1-800kbps` checkout on the configured bench.

```bash
./build-fpv800.sh
```

The script prints a new, private output directory under `build/`. It prepares both native 854 × 480 designs, builds the matching driver and eight host libraries, then synthesizes, maps, places, routes and verifies both FPGA images. No FPGA programming, driver installation or camera access occurs. It leaves the original worktree and board untouched. No recordings are needed.

The [rebuild record](rebuild-check.json) covers four fresh FPGA implementations. Both F and H were built once with archived wrappers and once using IP regenerated from the extracted Lattice packages. All four matched the original configuration, timing and pin reports. Only two to five timestamp digits in each raw bitstream differed. Every `release.bit` matched the corresponding hardware-tested file byte for byte. The full run with regenerated IP and host tests took about 38 minutes on the original machine. Individual IPK preflights also passed from a clean bundle clone, including F with no available LPDDR4 package.

| Build output | Contents |
|---|---|
| `F/release.bit` | On-chip design, seed 7 |
| `H/release.bit` | LPDDR4 design, seed 3 |
| `{F,H}/route/routed.bit` | Unmodified CAD output with the new timestamp |
| `{F,H}/final-audit.json` | Full signoff comparison for this run |
| `host/validation.json` | Host output hashes and synthetic test results |

| Command | Result |
|---|---|
| `./build-fpv800.sh preflight` | Check the exact 40 F and 41 H implementation inputs, including source order and constraints. No CAD tools required. |
| `./build-fpv800.sh --generate` | Use the two vendor IPKs and the checked-in settings to regenerate the IP wrappers and rebuild both designs. |
| `./build-fpv800.sh build --design F --skip-host` | Build only the on-chip design, seed 7. |
| `./build-fpv800.sh build --design H --skip-host` | Build only the LPDDR4 design, seed 3. |
| `./build-fpv800.sh host` | Rebuild and verify the short Linux driver, shared libraries and synthetic tests. |
| `./build-fpv800.sh map --out build/my-run` | Stop after synthesis and map. The output path must be new. |
| `./build-fpv800.sh route --out build/my-run` | Continue a verified map through timing, DRC, bit generation and comparison. |
| `./build-fpv800.sh verify --out build/my-run` | Recheck completed map and route files, the reproducible copies and, for a full build, all nine host binaries. |
| `./build-fpv800.sh restore` | Copy the two hardware-tested bitstreams from the private archive after checking SHA-256. This skips synthesis. |

Use `--jobs 1` for serial builds. Both implementations run concurrently by default. Use the same selection for map and route. Generated images, reports and licenses stay outside Git.

Run `python3 -IB fpv800/pilot/reproduce/test_verify.py` for offline tests of the verification logic. These tests need no IP packages or Docker images.

## Inputs that live outside Git

* Use the locally installed Docker image `lattice-radiant-2026.1:latest`, ID `sha256:dba56fd9a0fa798e57c377d834cf0a76d7d35df59df77102e5b7cf5330597816`. The tools are Radiant 2026.1.0.37.0 and Synplify X-2025.09LR-SP1. A different local tag can be supplied with `--image` if the image ID matches.
* Provide your own Radiant license in `$HOME/lattice/lic.dat`, or use `--license-file PATH`. The CAD containers mount this file read-only and use host networking for license service access. IP generation and the host compiler use isolated offline containers. No image is pulled.
* The [host build notes](../host/README.md) list the compiler image, kernel headers and AVX2 requirement. The kernel module targets the recorded Ubuntu 7.0.0-48-generic ABI. Use `--skip-host` to build just the FPGA files.
* On the original machine the private cache is `~/.local/share/transcodium/fpv800-radio-v1`. Set `FPV800_CACHE` to use another authorized location. The exact cached inputs are `F/{pcie_ep,pll_250}.sv` and `H/{pcie_ep,pll_250,lpddr4_mc}.sv`. Only the restore command needs the two `tested.bit` files. Retain this directory privately with the pinned tool images if the original environment will be retired. On a bench with the original full map and route trees, `./build-fpv800.sh freeze` can create a new cache after verifying every file. It refuses to overwrite one.
* To regenerate the vendor inputs using local IP packages, see the [IP generation instructions](../ip/README.md). The checked-in JSON and wrapper adjustments are sufficient to describe our configuration. The Lattice tools and IP packages are supplied separately.

## Rebuild on another machine

Preserve the Git history and the private build environment separately. A source bundle contains the entire branch including the two independent sets of RTL, host sources, constraints, Tcl, IP settings and expected digests. To make and reopen one, run the following commands with a fresh destination.

```bash
git bundle create ../certuspro-av1-800kbps.bundle refs/heads/certuspro-av1-800kbps
git bundle verify ../certuspro-av1-800kbps.bundle
git clone -b certuspro-av1-800kbps ../certuspro-av1-800kbps.bundle ../fpv800-rebuild
cd ../fpv800-rebuild
python3 -IB fpv800/pilot/reproduce/test_verify.py
```

On an authorized Linux x86-64 bench, provision the recorded local images, a valid license, Python 3.10 or later and the host prerequisites. The Ubuntu header packages were `linux-headers-7.0.0-48` and `linux-headers-7.0.0-48-generic`, both version `7.0.0-48.48`. Keep the images private. A local CAD image may include licensed tools and machine-specific license data. Matching version labels alone do not satisfy the image ID checks.

Choose either the exact wrapper cache or the two vendor packages. Set `FPV800_CACHE` to the private directory containing `F/`, `H/` and optionally `packages/` if it is outside its default location. The `freeze` command captures the wrappers and tested bitstreams. Keep the IPKs separately in `packages/` for regeneration. The build needs no historical worktree, old mapped databases or hardware connection.

```bash
./build-fpv800.sh --out build/rebuilt
./build-fpv800.sh verify --out build/rebuilt
```

With only IPKs, add `--generate` to the first command. Verification automatically reads the selected method from `run.json`.

## What constitutes a match

The selected designs are [F radio7](../cad/F/radio) and [H radio3](../cad/H/radio). Each includes its own release RTL, manifest, constraints and Radiant map Tcl. The branch entry point stages a clean copy and invokes those inputs directly. Older scripts under the experiment directories still document the historical, machine-specific runs.

The script checks the source list, file hashes, placement seeds, FPGA utilization, hierarchy and physical checksums. The intermediate Synplify netlist includes build-specific data. The audit records its `postsyn` checksum for diagnosis. The mapped, placed and routed checksums must match the originals. When continuing a map, the script also checks that its input manifest and database still match that run.

The script checks the three timing corners at the recorded clocks, all endpoint and clock-crossing reports, known uncovered paths, pin reports, and clean DRC. H has two known mapper drops on an unused controller PLL output. The verifier checks the specific constraints and the unloaded net. Both routed designs must report zero dropped constraints, zero unrouted connections and zero timing errors. See [the pinned report signatures](signatures.json) and [the verifier](verify.py).

| Timing check on the tested routes | F on-chip | H LPDDR4 |
|---|---:|---:|
| Worst setup slack at 100 °C | +0.214 ns | +0.098 ns |
| Worst setup slack at −40 °C | +0.207 ns | +0.131 ns |
| Worst hold slack at −40 °C | +0.020 ns | +0.010 ns |
| Constraint coverage | 99.9938% | 99.8776% |
| Uncovered connections | 10 | 266 |

The timing values come from the standalone post-route `timing` analysis in `route/routed.twr`. H's router estimates −0.105 ns setup slack during routing. The final analysis reports zero failing endpoints at all three corners. H also retains Radiant warning 71241014 for the board's DDR reference clock on AB19, which lacks a dedicated PLL connection. The narrow hold margins, uncovered connections and board clock assignment warrant review before changing boards or operating conditions. A reproduction check establishes equivalence to the tested releases under their original constraints.

For each design, `route/routed.bit` is the original output of this build. `final-audit.json` records its full hash, timestamp, configuration payload hash and comparison with the measured hardware image. Radiant stamps the header with the current date. Only after the complete payload and the rest of the header match, the script uses the recorded date in a separate `release.bit`. This copy must match the complete SHA-256 of the hardware-tested bitstream. No other bytes may differ. The CAD output is preserved unchanged. The two final hashes are under [final_hardware.json](../results/final_hardware.json).

```bash
(cd build/my-run/F && sha256sum --check SHA256SUMS)
(cd build/my-run/H && sha256sum --check SHA256SUMS)
```

Any different source, physical result or payload is reported as a failed reproduction. A successful build verifies the FPGA files and host components. Repeating the 16-video experiment requires the separate bench, original source recordings and a hardware session.
