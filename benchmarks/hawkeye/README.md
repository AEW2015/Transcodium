# HawkEye-targeted ProRes → AV1 RTL benchmarks

The two-stream model completed **24 pictures per stream with zero missed 50 ms deadlines** at a modeled 125 MHz codec clock and 40 arrivals/s per stream. Each stream repeated six unique progressive 3840×2160 ProRes 422 Standard pictures four times. Stream A used two slice workers on camera material. Stream B used four workers on a synthetic high-detail 4:2:2 sequence. Each retained private decode state, DDR slots and AV1 reconstruction context. They shared one 1080p AV1 encoder. [Timing traces](paced.csv) · [Results, fixture fingerprints and original receipt hashes](measurements.json)

## What changed the deadlines

The model preloads compressed pictures into separate DDR apertures. Its two 256/512-bit bank models use a 200 MHz memory interface, a 300 ns base read delay and 80 ns write visibility. The ordered bridge verifies writes by reading them back. The interleaved bridge admits ordinary reads during that verification and retains the same output-publication fence. Both short 125 MHz trials use the same two/four-worker allocation, memory reader, clips, arrival schedule and 50 ms deadline.

| Bridge | Modeled codec clock | Pictures per stream | A/B late | Worst A/B arrival-to-completion latency |
| --- | ---: | ---: | ---: | ---: |
| Ordered | 100 MHz | 6 | 3 / 2 | 54.209 / 56.614 ms |
| Ordered | 125 MHz | 6 | 0 / 0 | 46.008 / 47.536 ms |
| Interleaved | 125 MHz | 6 | 0 / 0 | 28.430 / 30.006 ms |
| Ordered | 125 MHz | 30 checked per stream from a longer run | 8 / 21 | 50.975 / 52.463 ms |
| Interleaved | 125 MHz | 24 | 0 / 0 | 28.430 / 30.056 ms |

On the first **24 pictures per stream** of the ordered 125 MHz run, A missed two deadlines and B missed fifteen. This matched-length comparison exposes backlog that the six-picture run ends too soon to reveal. In the interleaved 24-picture run, aggregate cadence was 79.785 pictures/s between the first and last completion, or 77.740 pictures/s from first arrival through final completion. Each stream had at most two outstanding pictures. The original runs compared the bitstreams with isolated captures and checked the decoded planes with dav1d and libaom. Physical host transfers, Arria 10 routed timing, resource fit and sustained board fps each need a separate measurement.

## Single-stream slice parallelism

The separate joined model tracks output retirement through its modeled host download fence. Its 125 MHz codec, 250 MHz PCIe-side model, 200 MHz memory interface and six distinct input pictures per clip were held fixed. Two and four private slice workers produced identical AV1 bytes and decoded pixels. The four-worker build duplicates slice processing and private caches. Its resource cost and achievable clock need a target fit. The [portable ProRes coefficient test](../../codecs/prores/README.md) covers the adaptive run/level arithmetic used in this type of worker.

| Clip | Two workers, worst of five release gaps | Four workers, worst of five release gaps |
| --- | ---: | ---: |
| Original camera | 19.727 ms | 17.556 ms |
| Held-out camera | 20.500 ms | 17.917 ms |
| High detail | 32.107 ms | 20.551 ms |

## Recompute

```sh
python3 benchmarks/hawkeye/verify.py
```

The CSV records integer picoseconds from the first modeled arrival in each run. B starts 12.5 ms after A. Both release a picture every 25 ms with a deadline 50 ms after arrival. The verifier checks stage ordering, all deadlines, worst latency and gap, peak outstanding pictures, aggregate cadence, and the single-stream release gaps. The published source paths identify receipts relative to the experiment's build directory. No simulator, original video or donor workspace is needed to check the trace arithmetic.
