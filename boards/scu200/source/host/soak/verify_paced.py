"""Hash each DMA completion while replaying a closed ProRes playlist."""
import csv
import hashlib
import json
import mmap
import os
from contextlib import ExitStack
from pathlib import Path
from statistics import median
import sys
from time import monotonic_ns

HOST = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HOST), str(HOST / 'soak')]
from capture import Codec, queued_results, validate_input
from live_capture import read_references


def main():
    codec_name, playlist, golden, digest, out, frames, fps = sys.argv[1:]
    playlist, golden, out = map(Path, (playlist, golden, out))
    frames, fps = int(frames), int(fps)
    if frames < 2 or fps < 0:
        raise ValueError('Expected at least two frames and a nonnegative frame rate')
    references = read_references(codec_name, golden, digest)
    manifest = json.loads((playlist / f'{codec_name}.json').read_text())
    out.mkdir()
    with ExitStack() as stack:
        stream = stack.enter_context((playlist / 'input.icpf').open('rb'))
        source = stack.enter_context(mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ))
        fd = os.open('/dev/scu200-codec-0000:01:00.0', os.O_RDWR | os.O_CLOEXEC)
        stack.callback(os.close, fd)
        codec = Codec(fd)
        if codec.queue_depth != 2 or codec.input_format != int.from_bytes(b'icpf', 'little'):
            raise ValueError('Unexpected SCU200 ProRes queue ABI')
        units = validate_input(manifest, source, codec.input_capacity)
        if len(units) != len(references):
            raise ValueError('Fixture and reference lengths differ')
        codec.reset()
        started = monotonic_ns()
        completions, waiting, latency, device_ms = [], [], [], []
        with (out / 'frames.csv').open('w', newline='', buffering=1) as receipt:
            writer = csv.writer(receipt)
            writer.writerow(('tag', 'source_index', 'deadline_ns', 'submit_ns', 'complete_ns',
                             'fpga_cycles', 'bytes', 'backlog_at_submit'))
            for result in queued_results(codec, units, source, frames, 0, started, fps):
                tag, index, release, _, submit, _, _, completed, job, payload = result
                size, digests, keyframe = references[index]
                if (tag != len(completions) or job.status & 7 != 2 or job.error_code or
                        job.result_tag != tag or job.result_pts != tag or
                        bool(job.flags & 1) != keyframe or job.output_bytes != size or
                        len(payload) != size or hashlib.sha256(payload).digest() != digests[tag % len(digests)]):
                    raise RuntimeError(f'Completion or byte mismatch on frame {tag}')
                offered = min(frames, 1 + (submit - started) * fps // 1_000_000_000) if fps else 0
                backlog = max(0, offered - tag - 1)
                waiting.append(backlog)
                latency.append((completed - (release if fps else submit)) / 1e6)
                device_ms.append(job.cycles / 250_000)
                completions.append(completed)
                writer.writerow((tag, index, release, submit, completed, job.cycles, size, backlog))
        gaps = [(b-a)/1e6 for a,b in zip(completions, completions[1:])]
        summary = dict(codec=codec_name, offered_fps=fps or None, requested_frames=frames,
                       verified_frames=len(completions), exact_bytes=True,
                       steady_fps=(len(completions)-1)*1e9/(completions[-1]-completions[0]),
                       max_completion_gap_ms=max(gaps), peak_latency_ms=max(latency),
                       missed_100ms=sum(value > 100 for value in latency) if fps else None,
                       peak_backlog=max(waiting), median_fpga_job_ms=median(device_ms),
                       elapsed_ms=(completions[-1] - started)/1e6)
        (out / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n')
        print(json.dumps(summary), flush=True)
    return 0 if summary['verified_frames'] == frames and not summary['missed_100ms'] else 3


if __name__ == '__main__':
    raise SystemExit(main())
