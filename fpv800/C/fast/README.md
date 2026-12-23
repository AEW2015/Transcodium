# Preallocated host tiling

The native input stays at 640×360 or 854×480. [Tiler](pack.py) allocates one ordinary 3,133,440-byte ctypes array per instance, initialized to neutral 128. The [C++ kernel](tiler.cpp) walks 64×64 superblocks and their 16×16 Morton-order blocks. It writes only visible Y, U and V spans. The last 360p block row has eight luma rows. The rightmost visible 480p block has six luma columns. The remaining border and transport fill persist between frames.

C stores each block in 384 bytes. D uses the same geometry and ordering with 640-byte spacing, so each 384-byte record retains a neutral 256-byte suffix. Use the matching module and library for the programmed image. Neither module opens a device.

```python
from C.fast.pack import Tiler
tiles = Tiler(854, 480)
payload = tiles.pack(native_i420)
```

Use one Tiler per synchronous consumer. The returned object is borrowed and mutable. Its contents remain valid until the next call. Pass the address and exact 3,133,440-byte length to the synchronous LPC7 submission. Keep the object alive and unchanged through completion. Do not use the zero-terminated ctypes value property. An asynchronous consumer would need separate buffers until each copy completes.

## Offline checks

Run in this directory with the experiment's existing Python and media. The build scripts use the host compiler when available or the offline cosimulation image. D's build places only its Python adapter and binary under D/fast.

```bash
PY="$HOME/amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/python"
./build.sh
"$PY" -B verify.py C
./build_d.sh
"$PY" -B verify_d.py
"$PY" -B diagnose.py
```

The regression compares the entire transport buffer to the corresponding stock packer, including padding and the final unused bytes. It checks instance isolation, stable output address, input guards, scalar compatibility, and exact native digests from both the 16-file set and previously captured camera runs. Comparison, capture reads, hashing, and resizing are outside the tiling timer. A read-only sliced input uses a NumPy view. Camera inputs are immutable bytes.

C passed all [4,975 archived inputs](verify-C.json). Both 480p RAM replay groups had median packing times of 0.042–0.043 ms with reuse and 1.64–2.10 ms with the original NumPy and bytes-join implementation. See [pack timings](speed-C.csv) for both resolutions, all measured groups, and minor page fault counts. These are offline CPU measurements under concurrent scoring.

D passed [964 archived inputs](verify-D.json) against [D's stock packer](../../D/lpc7d.py). The run covered 30 frames per clip at each size plus the first two camera frames from each corresponding live session. [Offline file timings](speed-D.csv) showed medians of 0.019 ms at 360p and 0.029 ms at 480p with reuse. The stock medians were 0.240 ms and 0.362 ms. These measurements exclude device submission.

## Interpreting the 480p camera retests

The [recorded timestamps](timestamps.csv) put median dequeue to ioctl entry at 3.49 ms for the inline endurance session and 5.78 / 5.80 ms for the two RAM logging retests. Median driver DMA timing stayed near 14.36 ms. Both RAM runs had a dequeue-to-store median of about 0.83 ms. The following interval from storage to ioctl entry was 4.98 / 5.04 ms. That interval includes the producer/consumer handoff, the AVX2 area resize, packing and request setup. The inline run has no stored timestamp.

Repeated allocation is one plausible contributor. In the offline RAM replays the original packer incurred about 746 minor faults per frame versus zero for reuse. [Process-local allocator controls](allocation.csv) also showed that a fixed input's stock pack time changed from 1.64 to 0.35 ms when increasing the trim threshold at the same 8 MiB mmap threshold. Median stock minor faults changed from 1,009 to zero. The reusable kernel had zero median faults under every tested policy. The controls ran only in isolated benchmark subprocesses.

Both logging groups showed allocation sensitivity during replay. The original sessions did not record page faults, allocator state, scheduling delays or individual packing times. They cannot establish which of these caused the difference. Verify the live effect with explicit queue, resize, pack and ioctl timestamps using the optimized path.
