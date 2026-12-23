# Earlier vector selection in the six-row motion cache

This is an optional change for a future implementation. The existing F build uses the original RTL. In the F Synplify report, the path from ingress `id[56]` to cache `cmd_addr[8]` passes through 15 logic levels. Its estimated propagation is 9.786 ns plus a 0.211 ns setup time. The report's inferred 5 ns clock differs from the codec's 12 ns target. Only timing analysis of a fresh routed build can establish slack.

## Change

The baseline computes frame visibility, vector eligibility, horizontal offsets and the 17-word record address in one cycle. [The patch](cache.patch) saves eight eligibility bits at the existing `START` edge and registers the vector before its first command. This adds twelve bits of RTL state, with no change to the memory or command pipeline.

* Centre is selected in `START`, including when motion is disabled.
* Each accepted column 15 advances the vector and shifts one saved bit. A zero bit selects centre for a masked candidate. Stalls preserve both registers. Nine groups of sixteen commands still issue in order.
* The existing SAD completion edge loads the winner for replay. All seventeen replay words use that same selection.
* A Verilator-only check evaluates the original choice expression on each valid issue cycle, including a held command.

## Use

`python3 -B stage.py <private-rtl-directory>` applies the change to a copy of the exact F motion cache, or writes the modified module to an empty private directory. The script pins the original SHA-256. [The generated module](variant/motion_cache.sv) can also be compared directly or copied into an otherwise identical staging tree.

`./verify.sh` compares five input modules with the original F map, builds with one compiler worker and a 460 MiB container limit, and runs the original selector and memory tests. It compares the full CSV byte for byte, including cycle counts, candidate columns, old-reference reuse, stalls, collisions, source preemption and interrupted restart. The memory guard defers the job while the host has 4 GiB or less available. This test does not run synthesis, place and route, or hardware.

## Measurement

The [selector regression](tests.csv) matched the original 16-row trace byte for byte. The two no-stall searches consumed 222,160 and 414,732 cycles at 360p and 480p respectively. No synthesis or routing was run for this change.

The [placement comparison](placements.csv) uses the existing mapped designs without this change. On F seeds 3, 5 and 7, the 100 °C setup margin at `cmd_addr[8]` was +3.567, +3.547 and +3.251 ns. These routes all passed hold. The failing paths appeared elsewhere. Seed 3 failed one reset endpoint. Seed 5 failed 47 result FIFO enables. Seed 7 failed 18 endpoints across the result FIFO, input FIFO, packet counter and DMA error flags. This evidence favors leaving the motion selector as built.

The [result pop experiment](pop/README.md) is an independent alternative targeting seed 5. None of these variants have been incorporated into the active folders.
