# Offline Q80 verification

Run from `boards/scu200/source/camera/imx477` with Python 3.11 or newer.
The synthetic tests check all three I420 padding regions and malformed IVF
lengths without FFmpeg or hardware.

```bash
python3 -B -m unittest discover -s ports/fixtures -v
```

For saved inputs, use FFmpeg with libdav1d, trace_headers, framehash and
`-enc_time_base demux`. Set `SCU200_CAMERA_FFMPEG` to a specific executable
if needed. Build the [one-tile oracle](../su65/quality90/model/README.md)
with the matching intra period. Set `CAPTURE` to your directory containing
`manifest.json` and its referenced IVF and padded I420 files. Set `ORACLE`
to the trusted executable you built.

```bash
python3 -B ports/fixtures/check.py capture "$CAPTURE/manifest.json"
# For a schema-1 replay
python3 -B ports/fixtures/board_replay.py verify "$CAPTURE" --tiles 1 --oracle "$ORACLE"
# For a schema-2 paired recording with pairs.jsonl and raw hashes
python3 -B ports/fixtures/board_replay.py paired "$CAPTURE" --tiles 1 --oracle "$ORACLE"
```

The replay checks compare the tile payloads and decoded pictures against
the model. The paired check also compares raw frame hashes, IDs, timestamps
and loss counters. The optional `--image` records a supplied file hash only.
These commands inspect saved data offline. They cannot establish which
image ran on a board.
