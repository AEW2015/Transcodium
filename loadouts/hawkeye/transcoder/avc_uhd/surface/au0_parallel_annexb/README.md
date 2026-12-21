# Sony AU0 Annex B admission for eight decoder lanes

The adapter scans the original resident Annex B access unit on FPGA RTL. It reuses the serial framer, header parser and live PPS scaling-list parser. The stager checks all five serial-parser source digests and adds an idle output to the header parser and its wrapper. The adapter accepts the original 240×135-macroblock layout, a common IDR identity and PPS, and slice starts at MB 0, 3840, 7920, 12000, 16080, 20160, 24240 and 28320. Its scope is UHD 4:2:0 High Profile AU0.

The scan writes each original tail token as one 32-bit word, with up to three RBSP bytes, a byte count and the terminal/error flags. Eight descriptors hold the exact header prefix, CABAC byte start, slice QP and half-open ranges of spool words. The flag-only last token is retained. The shared matrices and chroma offsets stay live in the selected PPS bank through picture retirement. The parser drains the access unit before raising admission or rejection. Admission requires all eight slice terminals and an external write fence. The memory adapter must provide one ordered reply for each accepted per-lane read, keep writes consumable through a fault, and report write fault before or with the write fence. Reset requires quiescing the adapter or discarding its prior-epoch transactions.

Wire `admitted_valid/ready` to the parallel picture's `start_valid/ready` and `lane_event_*` / `lane_data_*` to its eight existing decoder input ports. Drive `picture_retired` on consumption of the parallel picture's result, including error completion. One read may be outstanding per lane and one received tail token can hold under lane backpressure. At picture retirement, no new read starts. Previously offered or accepted reads drain before the spool slot is reusable. An errored or mis-framed memory reply closes the affected lane with one terminal error token. The decoder and picture writer still own CABAC positive termination, MB coverage and final surface publication.

The adapter keeps compressed payload in external memory. Each slot has a conservative capacity of 2,227,972 32-bit records or 8,911,888 bytes. The bound allows one record per input byte. Overlap would use two independently owned spool slots at up to 17,823,776 bytes, separate from the resident Annex B input and output surfaces. A DDR implementation needs packed-burst storage or coalescing with a small per-lane read cache. The logical word interface exposes each read and write separately for correct ownership.

At 125 MHz, the 2,227,972-byte one-byte/clock scan has a 17.823776 ms floor before real parser pauses, spool stalls and write retirement. Adding that scan floor to the existing prepacketized picture's 4,157,003 clocks gives a 6,384,975-clock sequential latency projection under otherwise unchanged decoder service. That picture has 9,663 clocks of margin at 30 Hz on its existing model. Double-buffering can overlap scan of the next eligible picture with decode of the previous one. At 30 Hz the conservative logical traffic is 66.84 MB/s resident input reads, up to 267.36 MB/s spool writes, up to 267.36 MB/s spool reads and 373.25 MB/s I420 writes. Packed transfer efficiency, shared DDR arbitration, decoder starvation and final drain need a joined measurement before assigning a steady-state rate. Parser admission, lane-feed service and pixel publication are separate intervals.

## Measured adapter replay

| External spool stimulus | Last original input byte | Fenced admission | Eight-lane feed |
| --- | ---: | ---: | ---: |
| Always ready, one-cycle read response | 2,230,485 cycles | 2,230,509 cycles | 843,673 cycles |
| Independent input, write, read and lane stalls | 2,602,494 cycles | 2,602,518 cycles | 3,851,401 cycles |

Each feed matched 2,227,538 original RBSP bytes and 2,218,936 spool words, occupying 8,875,744 bytes of external storage. The fence model waited 23 cycles after accepting the final input before exposing retirement. The stalled feed used up to eight outstanding word reads, independently scheduled per lane. The measured feeds ran with the adapter's lane scoreboard and a memory model. A shared DDR controller, live decode stalls and the I420 writer still need a joined run before measuring their combined service.

The return fault produced one terminal error token for the designated lane and drained six pending peer returns before reuse. A 4,096-byte truncation of the original access unit drained and rejected without releasing a descriptor. [Replay receipt](sony-au0-parallel-annexb-admission.json)

The optional triplet packer reduces the exact spool to 742,475 words with the same original decoder-input scoreboard. [Packed tail RTL and reproduction](coalesced/README.md)

## Reproduction

Use the stage produced by [stage_first_level_live_annexb.py](../../syntax/native_picture/chroma_first_level/stage_first_level_live_annexb.py), the byte-exact original Annex B AU0 and the corresponding native private vectors.

```sh
python3 replay_admission.py \
  --serial-stage /path/to/live-lint-verified \
  --annexb /path/to/au0.h264 \
  --vectors /path/to/private-picture-vectors.txt \
  --verilator /path/to/verilator \
  --work /path/to/new/output
```

The replay matches the input and vector digests to the [live serial result](../../syntax/native_picture/chroma_first_level/sony-au0-first-level-live-annexb.json). It checks all eight lane prefixes, CABAC offsets, PPS matrices, tail bytes and last markers against those original vectors. The spool stand-in exercises independent ready/valid delays, delayed write retirement, one read fault, pending-return drain and truncated-input rejection. The [prepacketized parallel decode](../au0_parallel_picture/sony-au0-parallel-ping-pong-retained-grant.json) supplies the separate decode and pixel publication result.

## Wide Annex B marker index

The separate marker stage accepts up to 32 original bytes per beat and emits masks marking the offset of each `01` terminating a short or long start code. It keeps a three-byte zero history across beats and resets that history at the end of each access unit. Two elastic stages hold offsets, masks and valid bytes in order across stalls. The exact original AU0 yielded all **17** start-code positions in **69,627 clocks** with ready output. An irregular-beat stalled replay checked the same offsets, and a directed test checked prefixes spanning word boundaries and frame resets. PPS parsing, NAL extraction, and lane admission are separate stages. [Marker index result](../au0_parallel_picture/sony-au0-annexb-marker-index.json)

```sh
python3 ../au0_parallel_picture/test_annexb_marker_index.py \
  "$ORIGINAL_ANNEXB_AU0" "$ANNEXB_MARKER_TEST" --verilator "$VERILATOR"
```
