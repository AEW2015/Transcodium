# FPGA-attached LAST store

[Shared-clock requester results](matched/shared/results.json) and [frame counters](matched/shared/frames.csv) are from Verilator with a deterministic AXI subordinate. The RTL is synthesizable. These measurements do not establish board training, physical memory latency, routing or timing closure.

## Pipeline

* G uses [last_axi.sv](last_axi.sv) behind the E codec. H uses [motion_axi.sv](motion_axi.sv) plus [a pair check](matched/guard.svh), F's six-row cache, its search logic and its entropy path. [Staging](matched/stage.py) checks the F/G snapshots and lists unchanged F modules by digest.
* After controller calibration and the synchronizer delay, a frame command identifies a profile and key status. Keys suppress old-picture reads. An inter picture requires a successful generation at the same profile. A descriptor or port fault blocks new work until a common port reset. Reset the controller and FIFO endpoints together so responses cannot survive generation reuse, requalify training and restart on a key. The store cannot distinguish a deliberately delayed response with a valid reused ID after an uncoordinated controller reset.
* Two 4 MiB slots start at byte offsets 0x01000000 and 0x01400000. Each pair of 272-byte records occupies 17 beats of 256 bits with no padding. The lower half carries the first 128-bit word. The engine issues INCR bursts at SIZE 5 on aligned addresses, capped at 64 words and split at 4 KiB boundaries. One read and one write burst can be outstanding. The address and data channels accept stalls independently, including W before AW.
* The active slot remains read-only. Every burst written to the other slot must receive a successful B response and an exact bytewise readback. After the final prior word has been consumed and the last verification succeeds, the client checks the completed packet and signatures and authorizes a swap. Authorization is irreversible. A commit acknowledgment precedes the first compressed byte. Early PCIe writes carry only the certified zero prefix.
* G prefetches linearly. H prefetches row-order horizontal pairs from the same Morton layout, independently checks the pair order requested by the motion cache, and sends 34 words per pair. The cache retains overlapping rows across stripes. H keeps a separate 32-bit integrity tag for each pair and bank because writes still follow Morton order. Tags are diagnostics and can collide. Readback and simulator data comparisons are byte-exact. Only pixel input, output and control cross PCIe.
* In the codec domain, starvation counts cycles requesting an unavailable prior word, write stalls count refused valid replacements, and drain wait counts cycles after both client transfers complete until drain notification. In the AXI domain, counters report beats, bursts, B replies, FIFO blocking, maximum gather and prefetch occupancy, and cycles without progress on pending read/write operations. First-data latency runs from AR acceptance to first R acceptance. A registered sample and class are available for each burst. The simulated p99 uses nearest rank. The existing PCIe snapshot exposes only a subset. The watchdog times out 32,768 clocks without AXI progress, with a 512-clock setting for direct fault tests. Client backpressure is unbounded.

## Evidence

[Standalone verification](standalone/results.json) logged 74 successful cases and 62 error or reset cases across both schedulers and two starting addresses. The second base sits one beat before a page boundary. Tests cover random handshakes, data stability, response errors, wrong IDs, wrong RLAST, data corruption, timeouts, calibration loss, partial writes, reset and recovery. The codec clock is 83⅓ MHz and the independent AXI clock 150 MHz. The responder injects a 13-cycle pause every 529 AXI cycles plus independent stalls and variable latency. These are synthetic blackouts. Its waveform has no DRAM timing model. The sequential path tests all five sizes with address tags. Replays use C's captured 360p and 480p LAST records. The motion test verifies nine-candidate decisions and costs against a pixel oracle on directed translations and noise. It covers the two supported motion shapes.

At 480p each inter picture transfers 15,232 words in each direction plus 15,232 verification reads. G issues 238 prior bursts and H issues 1,008. Both write and verify 238 bursts. [Bandwidth](standalone/bandwidth.csv) is calculated for 30 pictures per second with one key. The logical requirement is 28.758016 MB/s and the verification traffic adds 14.622720 MB/s. This excludes controller overhead, refresh, training and PCIe.

The matched requester places the AXI model at the physical-controller boundary. [Shared AXI and codec edges](matched/shared/frames.csv) follow G's revised clock choice. [150 MHz AXI](matched/frames.csv) was an earlier exploratory schedule. At both settings every packet and every reconstructed byte of ten H pictures matched the corresponding F simulation. Independent dav1d and libaom decodes agreed including coded padding. The shared-clock test rejected six negative requests with zero compressed output and no generation advance, including a corrupted prior pair and a failed write readback. Keep this evidence separate from board observations.

## Reproduce locally

Start in this directory with the existing C and F fixture captures, F/G staged RTL, G adapter probe and installed offline Verilator container. The matched commands use the camera virtual environment with NumPy and the existing two-decoder toolchain.

```bash
bash build.sh
bash motion.sh
python3 -B verify.py
cd matched
bash build.sh
bash shared.sh G
bash shared.sh H
python3 -B verify.py
python3 -B verify.py --shared
```

The scripts generate local simulators under ignored build directories. For H board staging, run `python3 -B E/ddr/matched/stage.py H/build/staged/rtl` from fpv800 only against a fresh copy of G's staged tree. The board path retains G's controller and pin constraints. Readiness still requires the industrial target, merged PCIe and LPDDR4 timing review, calibration, address testing in both picture slots under simultaneous PCIe traffic, reference and traffic counters, and decoder-verified captures from a proven image.
