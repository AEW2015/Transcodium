# Joined Sony AU0 replay

The wrapper connects the [compact Annex B admission stage](../coalesced/README.md) to the [sealed eight-lane decoder and shared I420 writer](../../au0_parallel_picture/sony-au0-parallel-ping-pong-retained-grant.json). The capture is one unchanged original 3840×2160 IDR access unit from resident memory. Admission first commits the complete compressed spool. The same RTL simulation then sends that spool to the eight native decoders and captures the accepted I420 DDR writes.

The replay preserves the original per-macroblock CABAC and sample checks, plus the writer's exact address, epoch, owner, AW/W data and B retirement checks. The simulator models resident-input line fetch and packed spool writes during scan. After admission, the memory model grants at most one combined 32-byte spool cache-line fill or completed I420 AW/W pair per cycle. Eight lane-local line caches serve word hits. Round robin chooses between the cache fill and pixel pair when both can issue. Partial AW/W pairs buffer until both channels have been accepted. Delayed B responses preserve lane attribution.

Times use one cycle origin at the Annex B load. The output reports final input acceptance, fenced admission, first and last per-lane spool read, distribution completion, first and last per-lane I420 pair, decoder terminals, final B response and picture publication. Shared memory arbitration counters show read/write contests and the subset in which a read deferred a pixel write. This is a single-picture RTL run under a modeled memory controller. Sustained cadence needs a multiple-picture run with overlap and measured memory service.

The stage uses the [retimed picture stage](../../au0_parallel_picture/stage_au0_parallel_picture.py), its [checked replay driver](../../au0_parallel_picture/stage_au0_parallel_replay.py), the [directed ping-pong writer proof](../../au0_parallel_picture/sony-i420-ping-pong-directed.json) and the original [live serial source stage](../../../syntax/native_picture/chroma_first_level/stage_first_level_live_annexb.py).

```sh
python3 replay_joined_annexb.py \
  --serial-stage /path/to/live-lint-verified \
  --staged /path/to/parallel-lint \
  --linked /path/to/parallel-replay-preflight \
  --isolated /path/to/sony-i420-ping-pong-directed.json \
  --annexb /path/to/au0.h264 \
  --vectors /path/to/private-picture-vectors.txt \
  --stock /path/to/stock.i420 \
  --verilator /path/to/verilator \
  --work /path/to/new/output
```

Use `stage_joined_annexb.py` with the source arguments to emit the bound-wrapper lint receipt without compiling the replay. The executable takes its schedule as the fourth argument. Use `0` for the ready profile or `1` for the stressed profile.
