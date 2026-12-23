# Why two H runs differed

**One input clock was sufficient.** In the production H application's Verilator simulation, delaying a single input word by one 83⅓ MHz clock (12 ns) reproduced both recorded outcomes on clip 04, Millennium Force. The two simulated streams each matched the corresponding board run's packet lengths and 128-bit LAST checks on the key and the next two pictures. This is a controlled demonstration of a mechanism. The hardware trace contains frame-level counters only. It cannot tell us the exact timing of each word on the board.

## Physical evidence

[Board comparison](board.csv) checks archived measurements, with matching image, input hashes before and after filtering, frame IDs, key positions and controls within each pair. Each pair spans 14,850 pictures, including 184 keys. A new inter difference means the previous LAST checks agreed and the current checks differ.

| Replays compared | Keys differing | Inter after matching LAST | New inter differences | Pictures differing in length | Δ VMAF before deadline effects |
|---|---:|---:|---:|---:|---:|
| pilotH vs splitH | 79 | 8,184 | 0 | 5,678 | +0.00028 |
| pilotH vs finalH | 71 | 9,122 | 0 | 4,945 | −0.00246 |
| baseH vs guardH | 102 | 6,489 | 0 | 7,093 | +0.00781 |
| baseF vs guardF | 96 | 7,187 | 0 | 6,464 | +0.00185 |

VMAF here is the mean across 16 per-clip means before delivery effects. For pilotH vs splitH, every one of 6,482 inter pictures following a different LAST stayed different. The mean absolute size difference was 1.47 bytes per picture. H keys perform zero prior reads. The on-chip F comparison shows the same pattern. The data support sensitivity to input timing as a shared explanation. Comparing elapsed deadlines across these independent runs also includes scheduler and encoder variation. Use within-run replay of fixed packet lengths and release times to assess the effect of sending an early prefix.

## Controlled simulation

The hash-checked H mix RTL uses the original 854×480 native host input, Sol conditioner, gain 1, motion price 5 and allocation 15. The simulation directly drives the ingress, includes the real LPDDR4 AXI adapter, and substitutes a checked AXI responder for the physical controller. A 3-of-4 producer offers at most one word a cycle, catching up after backpressure. Its available-word count in cycle t is floor((3t + phase)/4). All transfers hold data through stalls.

For clip 04 the reference case uses phase 1. The intervention withholds one unissued word on cycle 366421 of the key only. Subsequent inter pictures have identical external controls. Both simulated keys saw zero stalls accepting LAST writes and used the same AXI seed. Each used 15,232 verified writes and 15,232 verification reads of 32 bytes. No prior picture was read.

| Observation | Reference | One-cycle delay |
|---|---:|---:|
| Dispatch cycle for block 1717 at x=624, y=448 | 366422 | 366423 |
| Bytes emitted so far | 3,088 | 3,089 |
| Registered excess in units of 1/4096 B | 259,341 | 263,437 |
| Pressure | 3 | 4 |
| Luma limit after local adaptation | 1 | 2 |
| Retained nonzero luma terms | 4 | 2 |
| Key bytes including OBUs | 3,217 | 3,218 |
| Following two picture sizes | 3,179 and 3,145 | 3,176 and 3,145 |
| Matching hardware length and LAST fields | splitH | pilotH |

Only one of the 1,792 block dispatch cycles changed. The [block trace](dispatch.csv) shows identical cumulative targets (12,385,011 units at block 1717) and one queued block. [last_stream.sv](../../cad/H/mix/rtl/last_stream.sv) increments its byte count while entropy output proceeds. At dispatch, lines 159–175 use the registered difference between emitted and target bytes. That difference lags the current byte counter by one cycle. The delayed sample crossed a pressure threshold at 262,144 units. [last_worker.sv](../../cad/H/mix/rtl/last_worker.sv) applies that feedback to coefficient retention. Across this key, eight hints, ten packed coefficient block signatures and 33 reconstructed blocks changed. [delta.csv](delta.csv) compares each case against phase 1. Changed samples count bytes in the 272-byte LAST records. The comparison of LAST records is byte-exact. Packed coefficient signatures are an auxiliary 64-bit diagnostic.

[strip_store.sv](../../cad/H/mix/rtl/strip_store.sv) presents a source block when its final sample arrives. The next dispatch needs that block, reference readiness, and coefficient queue space. The two-slot queue lets entropy advance while input is delayed. Hardware ties tile byte readiness high in [ingress_pair.sv](../../cad/H/mix/rtl/ingress_pair.sv). Host output splitting occurs after packet creation. A future deterministic rate controller could use a byte count captured at a fixed earlier block retirement, then repeat the timing, bitrate and quality tests.

The key-only phase sweep used phases 0, 1 and 2 for the first picture of every source. At least one phase reproduced the observed length and LAST check on 13 of 16 first keys for each of pilotH and splitH. Clips 06, 11 and 15 were outside these three outcomes. This post hoc match diagnoses feasibility. It does not infer the board's actual phase. On clip 04 repeating phase 1 gave identical packet, reconstruction and trace hashes. Changing only the responder seed kept the packet and reconstruction hashes unchanged. An intentionally severe key write stall, forcing WREADY low for 6,000 clocks per 20,000, changed the output. This stress case is synthetic.

[Simulation rows](sim.csv) and [proof](proof.json) cover 66 pictures including controls. Both dav1d and libaom reproduced all 32,169,984 bytes of padded LAST records independently, checked directly against accepted writes. Physical comparison uses the recorded 128-bit check and packet length. No claim of byte equality to discarded physical video is made.

## Reproduction

Check the retained evidence with standard Python from this directory.

```bash
taskset --cpu-list 0-3 nice -n 10 python3 -B audit.py
```

Reproduce the experiment in a clean directory at this project location, with the local offline Verilator container, project dependencies and original benchmark sources installed. The build uses two jobs. Tests run sequentially. Scratch media are temporary. The final cleanup checks the generated files against the manifests before deleting the private build directory.

```bash
set -e
py=$HOME/amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/python
taskset --cpu-list 0-3 nice -n 10 bash build.sh
taskset --cpu-list 0-3 nice -n 10 "$py" -B repeat.py
taskset --cpu-list 0-3 nice -n 10 python3 -B audit.py
taskset --cpu-list 0-3 nice -n 10 python3 -B cleanup.py
```
