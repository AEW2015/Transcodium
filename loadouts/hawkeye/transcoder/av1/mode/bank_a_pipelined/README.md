# Ordered Bank A camera tile reads

The issue controller allows one outstanding native request from each tile under the same AXI read ID. It records acceptance order, leaves a stalled AR offer stable, and routes each terminal response to the tile that issued it. A malformed multi-beat response drains through its actual terminal beat without retiring the other tile.

The staging tool applies the issue controller to the verified line adapter. Its optional UV strip retains 16 native lines per tile, one for each chroma row within a leaf. This lets the later Cr scan reuse the aligned lines already read for Cb. The 1,920-byte pitch puts successive rows in distinct indexes when the native line number is shifted right by two. Full address tags and the surface start fence prevent stale cross-leaf or cross-lease reads.

The directed replay checks two overlapping requests, simultaneous issue and retirement, wrong response ID, an error response, nonterminal drainage, and all 16 exact UV row hits on both tiles. The live first-frame replay measures the integrated camera packet separately. [Directed receipt](camera-bank-a-issue-directed.json) · [Live packet test](../bank_a_issue_packet/README.md)

```sh
python3 loadouts/hawkeye/transcoder/av1/mode/bank_a_pipelined/test_camera_line_issue.py \
  "$ISSUE_RUN" --verilator "$VERILATOR"
```
