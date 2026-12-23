# LPDDR4 picture-slot workload

Run from `fpv800` with the camera notebook Python and its sibling FFmpeg. The scripts only read files. They need the corresponding route63 image and existing `verify/build/libcheck.so` for each selected design.

```sh
PY="$HOME/amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/python"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
"$PY" -B E/bench/regions/test.py
"$PY" -B E/bench/regions/analyze.py K --first 1
"$PY" -B E/bench/regions/analyze.py K H > E/results/regions.json
```

Either architecture can be run alone. Each selects primary 30-frame file captures 01 through 16 from `evidence/boardK/K-1080p30` or `evidence/boardH/H-480p30`. Status is `PASS` for complete verification of the selected inputs, `PASS_SUBSET` for a successful shorter run or `FAIL_OR_INCOMPLETE` with a nonzero exit code on a mismatch. There is no threshold for natural-video diversity.

The analyzer checks image and file digests, profiles, packet boundaries, frame IDs, key cadence, generation and transfer counts. It decodes each uncropped stream with dav1d and libaom, compares decoded and repacked stream digests and requires both to match every returned 128-bit LAST check. It uses `review/last.py` to replay the exact write order including coded padding. Superblocks are raster-ordered, with 16×16 blocks in Morton order. Each block contains 256 column-major Y bytes, U and V values from two constant 8×8 blocks and 14 zero bytes. Two records occupy 17 consecutive 32-byte AXI beats.

| Design | Coded pixels | Records | Bytes per slot in use | Beats per picture | Write replies |
|---|---|---:|---:|---:|---:|
| K | 1920×1088 | 8,160 | 2,219,520 | 69,360 | 1,084 |
| H | 896×512 | 1,792 | 487,424 | 15,232 | 238 |

## Reading the JSON

Under `architectures.K` or `architectures.H`, `receipts` identifies each source and its generation range. The generation low bit gives the logical write slot at 0x01000000 or 0x01400000. Every commit increments generation and flips the slot, including keys. Inter pictures also read the opposite slot. The 4 MiB slots each receive 240 writes in the complete run. The 464 prediction reads are attributed by the recorded generation. Intervening trials at other sizes account for gaps between clips.

* `slots[].traffic` sums captured counters. Each write burst receives a B response before the controller reads back and compares all 256 bits of each beat with its retained write buffer. Successful publication also requires the previous picture check on inter frames. K compares a 128-bit fold over the old stream, H compares a 32-bit fold per reordered pair of records. See `K/build/map6/inputs/last_axi.sv`, `H/build/map6/inputs/motion_axi.sv` and their `ingress_pair.sv` files.
* `within_scene_same_slot` compares byte positions in pictures two ticks apart. Each position has 14 comparisons per clip and 224 in the complete run. `changed` counts positions differing at least once, `static` counts those never differing, and `changes` counts events. `y_uv` excludes structural filler. `over_all_selected_writes` counts bytes and individual bits taking multiple values anywhere in the selected pictures. Only this diversity measure and the address histories include values across clips.
* `verified_writes` counts unordered 32-byte address pairs **within one slot** whose reconstructed values differed in at least one selected picture. Equality uses exact byte histories, with no hash approximation. `single_bit_pairs` restricts each count to address pairs differing in one AXI byte-address bit. `writes_followed_by_prediction_read` repeats the analysis using only pictures reread for a later prediction in that clip.
* `opposite_slots_same_offset` compares adjacent reconstructed pictures at the same offset in opposite logical slots, 29 comparisons per clip. It measures payload contrast. It cannot establish physical isolation of the slot-select bit A22.

## Limits of the evidence

These are encoder workloads during PCIe DMA. BAR counters describe transactions. The host sees a rolling check that can collide and has no raw physical RAM dump. The payload statistics describe intended reconstructed writes. K consumes each old record before replacing it, and H prefetches old stripes. Both can therefore work with the two logical slots aliased at the same physical offset. Immediate burst readback can also miss aliasing when the next burst overwrites an earlier one. A differing payload pair supplies an opportunity to detect a fault only if the read sequence observes the corruption.

Standalone memory BIST would independently write both footprints before reading either, use complementary address-dependent patterns, reverse the traversal and check retention. This analysis cannot verify untouched addresses, arbitrary data patterns, electrical margins or long-term retention.
