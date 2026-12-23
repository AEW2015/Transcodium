# Inter block skip

On the first five pictures of each of the 16 native 854×480 clips, the skip syntax saved **536 bytes out of 190,095 inter-picture bytes (0.282%)** at fixed retained levels. All 16 keys matched byte for byte. Among the 64 inter pictures, 39 became smaller, 23 became larger and two kept their size. Clips 07, 09, 10 and 12 grew. With 35,350 whole-block skips across 114,688 inter blocks, most savings are small because the original syntax already compresses empty transforms efficiently. Measure the adaptive encoder separately to see how rate feedback spends any savings.

## RTL

[stage.py](stage.py) applies to a private copy of D's staged RTL directory. It changes four modules and preserves the outer core interface. The source manifest stays the same.

- On each accepted packed coefficient row, record presence per lane. The first row initializes the queue slot. Include all 16 luma rows and both DC chroma rows. This predicate uses the actual retained 10-bit levels.
- For an inter block with all zero levels, suppress coefficient fetches and hold the queue slot pending retirement. Send the block skip symbol plus all normal reference and motion symbols. Replace the three sets of coefficient contexts with zeros over three clocks before releasing the slot. Key pictures keep D's existing syntax.
- Count skipped blocks immediately above and to the left. The inverse CDF seeds for contexts 0, 1, 2 are 1097, 16253 and 28192. These match libaom's default_skip_txfm_cdfs in av1/common/entropymode.c. Logical addresses 528, 544, 545 have independent updates at rows 347, 292, 297. Fixed PART16 always uses address 516. Its unused addresses 517 and 518 were repurposed, so a future variable partition encoder must reallocate these rows.

## Reproduce

Run from this directory. Only the private simulation directory and local results are written. For board staging see [E/board.py](../board.py).

```bash
./build.sh
PY="$HOME/amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/python"
"$PY" -B verify_skip.py
```

The [monitor](monitor.hpp) observes Verilator handshakes during stalled LAST reads, writes and output. It checks packed levels, skip contexts, symbols, coefficient transfer counts and retirement order. [D's original entropy replay](plain.cpp) receives E's exact packed rows and independently emits its original syntax. Both libdav1d and libaom must decode each of the two streams to the exact E reconstruction, including padding.

[Results](results.json) and [per-picture records](frames.csv) cover 107 pictures and 67,878,912 checked reconstruction bytes per decoding path. The file windows use Q160. Directed sequences cover 480p Q160, 360p Q160 and a 360p Q120 core-only check. The model exercises every skip context and all eight Y/U/V coefficient-presence patterns. This experiment measures the cost of syntax on a fixed transcript. Its original-entropy replay does not run D's rate controller or measure physical hardware.
