# Receiving single-tile AV1

The FPGA emits keyframe entropy bytes. A transport must preserve the
first, last and abort flags at each `byte_valid && byte_ready` transfer.
Start a tile at first. A last transfer contributes its data byte on success.
On abort, discard the entire tile including the terminal beat. Discard an
open tile on reset too. Every subsequent complete tile is independently
decodable.

For files, save one successful tile per file and pass the paths in display
order. The packer writes a new 1920×1088 IVF with a 1920×1080 render area,
Q80 headers and sequential presentation timestamps. Playback defaults to
30 fps. It assumes the upstream stream conforms to this profile.

```bash
python3 -B host/pack.py output.ivf frame-0.tile frame-1.tile
```

AV1 OBU_FRAME and IVF place sizes before the tile. For an incoming stream
of unknown size, `write_frame` can write directly to a seekable recording and
fill in the sizes on successful completion. It reserves five bytes for the
AV1 length field. The receiver supplies one chunk iterator per frame. That
iterator must **raise on abort, reset or lost data** so the partial recording
is truncated to the preceding frame. Use the count of successful frames in
the final IVF header.

```python
from pack import ivf_header, write_frame

def record(path, received_tiles):
    count = 0
    with open(path, "xb") as out:
        out.write(ivf_header(0))
        for chunks in received_tiles:
            try:
                write_frame(out, count, chunks)
            except InterruptedError:  # transport signaled a canceled tile
                continue
            count += 1
        out.seek(0)
        out.write(ivf_header(count))
```

When the transfer length is already known, pass `tile_bytes` to
`write_frame` to use the original profile's minimal length encoding.
This is the mode used by the command-line packer. A forward-only stream
needs the sizes before the IVF frame header can be sent.
