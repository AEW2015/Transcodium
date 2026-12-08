# Tile coefficient neighbors

`av1_coeff_neighbors.sv` tracks coefficient state for three independently ordered planes, with one above entry per column and two left entries per plane. The geometry defaults to 30 × 34 blocks per plane. Each plane visits 2×2 superblock groups in raster order, then visits each group's top-left, top-right, bottom-left and bottom-right blocks. Use positive even dimensions of at least two blocks. For the default geometry, one tile plane covers 960 × 1088 coded luma pixels or 480 × 544 coded chroma samples.

Start a fresh tile through `tile_start_valid/ready`. A block starts with `block_start_valid/ready` and its plane and grid coordinates. Accept the returned `skip_context` and `dc_sign_context` through `context_valid/ready` before retiring the block through `block_retire_valid/ready`. Set `retire_nonzero` when its EOB is nonzero and supply its signed quantized DC level. A zero DC is valid on an AC-only block. The state updates only on retirement. The luma skip context is zero and the chroma context is seven plus the number of nonzero available neighbors. The DC sign context sums neighbor signs across visible 4×4 units. At the 1080p bottom, the above edge has eight luma entries and the left edge has six. Chroma has four above and three left. When signs oppose there, the above edge determines the context. Set `CROPPED_BOTTOM` for grids with a partial last row. The default 30×34 grid enables it. Top and left tile edges suppress stale storage, and valid block order ensures each subsequent read has a write in the active tile.

The module rejects an unexpected coordinate, invalid plane, or nonzero DC on an all-zero block. `tile_error` fences subsequent block activity, and a new tile recovers. `tile_complete` remains high after every plane's final block retires until the next tile start.

The Verilator test compares against full coordinate-indexed Y, Cb and Cr grids across three tiles. It covers independent plane interleaving, all skip and sign outcomes, 59 opposing signs at the cropped bottom, legal backpressure, tile reuse and malformed requests. [Verification receipt](coeff-neighbors-result.json)

```sh
python3 loadouts/hawkeye/transcoder/av1/entropy/neighbors/test_av1_coeff_neighbors.py "$WORK"
```

## Live coefficient tile

`av1_dc_live_coeff_tile.sv` feeds the neighbor contexts into the existing mixed-size coefficient tile. Supply each plane and block coordinate along with the reconstructed border payload, and hold these inputs until `border_valid/ready` transfers. The wrapper masks the tile edges from those coordinates. It updates the neighbor bank when `summary_valid/ready` transfers an accepted nonzero EOB flag and signed quantized DC. This summary can transfer before or after the last reconstructed pixel. The wrapper admits tile finish only after the final block of each plane and the coefficient tile have retired. Reset the assembled path if it reports `tile_error`.

The live replay visits a 2×2 block crop of the original six-picture P1 scaler capture in causal order. Its bench returns prior RTL reconstructed borders to each subsequent block. It checks every reconstructed sample and coefficient summary against libaom, then compares the coefficient range bytes against libaom using the independent causal contexts. [Live tile receipt](live-coeff-tile-result.json)

```sh
python3 loadouts/hawkeye/transcoder/av1/entropy/test_av1_dc_coeff_tile.py "$SCALER_NV12" "$LIVE_RUN" \
  --libaom-source "$AOM_SOURCE" --libaom "$AOM_BUILD/libaom.a" --live-context
```
