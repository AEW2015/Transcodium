# Native PCIe TX queue timing experiment

K route 53 misses setup from the hard PCIe block's VC_TX_READY0 to the
occupied register at 250 MHz. The cold corner reports −0.293 ns, and hot
reports −0.101 ns. At cold the hard block contributes 2.079 ns, followed by
1.320 ns of routing and then 0.196 + 0.381 + 0.204 ns through two LUTs and
their intervening route. The separate APB reset violations also require attention.

In both H and K map5 netlists the full and read-slot flags use a single LUT
from ready, with synchronous reset on the flop. Occupied has a five-input
update including reset and two LUTs from ready. The TX-only proposal keeps
the refill term (valid OR full) independent of ready and gives occupied an
explicit synchronous clear. This allows a final LUT with at most four inputs
even if the clear is folded into the LUT. Arbitration may acquire an extra
logic level, so inspect both sides of the register in the next map and route.

From fpv800, run `bash E/physical/tx/verify.sh` to create a private candidate,
prove equivalence of the two full-width queues with Yosys, and compare both
to a FIFO scoreboard under Icarus. The files in build include the proposed
bridge_top.sv, logs and hashes. All 447 equivalence points passed. Simulation
covered all occupancy, valid, ready and reset combinations over 100,008
cycles with 59,424 accepted, 58,979 retired and 445 discarded by reset.
The design adds no clock cycles and no timing exceptions.

Run `python3 -B E/physical/tx/inspect_map.py K/build/map5 H/build/map5` to
inspect the original ready paths. A future candidate should show one LUT
to each of occupied, full and read_slot. The inspection expects the current
Synplify module and signal naming, and fails on unfamiliar structures.

Any use in physical staging needs a separate review of the exact new input
hash and a fresh map, STA, DRC and hardware validation. The queue proof does
not establish timing closure, reset release timing, or hardware behavior.
