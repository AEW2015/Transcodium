# Rebuild the 480p F and H host components offline

The two radio releases used the same short Linux module and host libraries. This build reproduces the module and eight shared objects, then tests the submission path in memory. It makes no synthesis, driver installation, network or board requests.

From the checkout root, pass one **absolute path that does not yet exist**. Its parent must exist. All generated files stay in this directory.

```sh
mkdir -p build
out="$PWD/build/radio-host"
fpv800/pilot/host/build.sh "$out"
(cd "$out" && sha256sum --check --quiet SHA256SUMS)
cat "$out/validation.json"
```

Use an x86-64 Linux host with AVX2, Python 3, Bash, GNU coreutils and Docker. Install these prerequisites before working offline.

* The local image `cpnx-rtl-cosim:26.04` must match the image ID in [targets.json](targets.json). It supplies Ubuntu GCC 15.2.0-16ubuntu1, Python and kbuild tools. The script runs by image ID with networking off, no capabilities, a read-only root filesystem and no board mounts.
* Provide the complete Ubuntu header trees `/usr/src/linux-headers-7.0.0-48` and `/usr/src/linux-headers-7.0.0-48-generic`. The build mounts both read-only and always targets this kernel ABI. The module is specific to the recorded kernel and PCI address. The script never loads it.

## Outputs and checks

[targets.json](targets.json) lists every pinned input and expected binary digest. The module is `driver/lpc7.ko` under the output directory. The eight libraries use their original relative locations below `fpv800/` in the output. The build stages the 640-byte tile stride from [tiler.cpp](../../C/fast/tiler.cpp) as in the D build, leaving the source tree intact. The generated `validation.json` records hashes, module metadata, request layout and synthetic test results. `SHA256SUMS` covers the staged sources, nine pinned binaries, validation code and results.

The measured pair was F radio7 and H radio3, both 854 × 480 at 30 fps, mode `g001c5q15k45j`, at a 784 kb/s AV1 payload budget. The host uses a full 3,133,440-byte staging allocation. The driver copies only the first 1,150,976 bytes, comprising 1,792 records of 640 bytes and a final 4,096 neutral bytes. The return buffer is 524,288 bytes. The checks cover the 48-byte ioctl layout and ioctl numbers, actual F/H submitters with a synthetic ioctl stub, Morton packing against both Python adapters, key/inter metadata, observation fields, invalid completions, a forced cut, 45-picture cadence and the rolling 98,000-byte cap. The AVX2 filter and reference implementation must agree on output pixels and history, including unchanged chroma. The SHA-256 of six synthetic input payloads must match the value computed with the original libraries.

The clean build matched all nine binary hashes. It passed 24 filter comparisons, six accepted synthetic requests per architecture and 26 rejection cases. On the recorded header installation, kbuild reported a different pahole version and skipped BTF generation because vmlinux was absent. The resulting module still matched the original SHA-256 exactly.

These checks cover host preparation and framing. The test uses artificial payloads and a forced scene change. Real entropy decoding, automatic cut detection on footage, live camera capture, timing, DDR telemetry and board deployment require separate tests. The build does not invoke the historical bench harness, whose paths and preflight checks are specific to the original installation.

## Provenance and licensing

The GPL-2.0-only [driver](driver/) is the measured LPC7 variant. Its source credits the CertusPro-NX Gen3 ×4 evaluation's `source/linux/cpnx_dma.c`. The project source came from `Transcodium-Lattice-AV1-AV2/loadouts/lattice-av1-av2/bench/certuspro/pcie_av1/linux`. The archived [patch](../../again/astra/driver/lpc7.patch) changed the input length and module description. The source hashes agree with the staged values in the [original build record](../../again/astra/driver/inputs.json). This directory includes those exact patched C/H files, Makefile and [GPL text](driver/COPYING). The checkout's top-level Linux driver serves a different transport.

The expected binary hashes come from [radioF](../bench/radioF.json), [radioH](../bench/radioH.json) and their [F](../../duel/runF/lock.json) and [H](../../duel/runH/lock.json) host locks. The short module's source version is `CCD145D6D9E72C7E28D5C68`. Its SHA-256 is `e7e5e578b302bcbcefa11eb5613a17e4de059ff0825264f7f325b71b03756ef3`.
