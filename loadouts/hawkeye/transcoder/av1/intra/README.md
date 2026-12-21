# AV1 square DC intra prediction

`av1_dc_predict_square.sv` computes the scalar 8-bit `DC_PRED` value for a 16×16 or 32×32 transform block. It averages the available reconstructed neighbors and rounds a half tie upward. If both neighbors are unavailable, the predictor is 128. [AV1 DC intra prediction process](https://aomediacodec.github.io/av1-spec/av1-spec.pdf#page=261)

Present one complete reconstructed top row and left column with `req_valid`. Pack the first sample into the low byte of each border. `top_available` and `left_available` indicate whether the corresponding neighbors are valid at the current transform position. Assert `tile_top` or `tile_left` for a transform on the corresponding tile boundary. These inputs mask stale neighbors from other tiles even when the availability input is high. The caller determines causal availability and supplies boundary samples with the AV1 edge extension for partial blocks.

The module accepts a request on `req_valid && req_ready` and returns `dc_value` on `dc_valid && dc_ready`. A two-stage elastic pipeline can accept one request per cycle when the response sink is ready. It holds responses stable across backpressure. Synchronous reset flushes both stages.

Latch one response per plane and transform position. Replicate the scalar as `{4{dc_value}}` for the forward `predictors` port and the inverse `prediction` port of the [transform/reconstruction stage](../quality/av1_transform_reconstruct.sv). Retain that value through the final reconstruction transfer for the block. A scheduler overlapping blocks can keep the scalars with their block tags. Future blocks' borders come from reconstructed pixels committed in tile coding order.

## Verify

From the repository root, use Verilator, a C++ toolchain, and `LIBAOM` pointing to the libaom 3.8.2 static reference library.

```sh
python3 loadouts/hawkeye/transcoder/av1/intra/test_av1_dc_predict_square.py --libaom "$LIBAOM"
```

For each size, the test compares 8,336 directed and randomized blocks to libaom twice. The schedules cover uninterrupted transfers and independent request/response stalls. Directed inputs cover every availability and tile-mask combination, stale border bytes, half ties, and the maximum border sums. The test also resets both stages while holding a response. [Verification receipt](dc-predict-result.json)
