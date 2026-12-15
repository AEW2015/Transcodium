#!/usr/bin/env python3
"""Compare full JPEG images with SU65 intra AV1 on the same 30 J31 pictures."""
from concurrent.futures import ThreadPoolExecutor
import argparse
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
PORTS = HERE.parents[2]
sys.path[:0] = [str(PORTS / "fixtures"), str(PORTS / "su65/quality90/model"),
                str(HERE.parent / "host")]
from check import FFMPEG, RAW, file_hash
from oracle import q, transform
from pack import ivf_header, write_frame

FRAMES = FPS = 30
MODEL = "vmaf_v0.6.1"
FF = [FFMPEG, "-nostdin", "-xerror", "-v", "error", "-filter_threads", "1", "-threads", "1"]
OUT = ["-fps_mode", "passthrough", "-pix_fmt", "yuv420p", "-f", "rawvideo"]


def score(ref, decoded, sizes):
    if decoded.stat().st_size != ref.stat().st_size or len(sizes) != FRAMES:
        raise ValueError("Frame count mismatch")
    metrics = decoded.with_suffix(".json")
    subprocess.run([q.HOST["find_vmaf"](), "-q", "-r", ref, "-d", decoded,
                    "-w", "1920", "-h", "1080", "-p", "420", "-b", "8",
                    "--threads", "2", "--json", "--model", "version=" + MODEL,
                    "-o", metrics], check=True)
    data = json.loads(metrics.read_text())
    if [f["frameNum"] for f in data["frames"]] != list(range(FRAMES)):
        raise ValueError("Incomplete VMAF result")
    return dict(total_bytes=sum(sizes), peak_bytes=max(sizes),
                mbps=round(8 * FPS * sum(sizes) / FRAMES / 1e6, 6),
                mean_vmaf=data["pooled_metrics"]["vmaf"]["mean"])


def av1(ref, recording):
    work = ref.parent
    q.build(work, lambda src: transform(src, 28, 1, 0, 1, 0, period=1))
    subprocess.run([work/"sweep", "80", "--fixed-tile", work, ref, "1088", str(FRAMES)],
                   check=True, stdout=subprocess.DEVNULL)
    ivf, decoded = work/"intra.ivf", work/"intra.i420"
    sizes = []
    with ivf.open("wb") as stream:
        stream.write(ivf_header(FRAMES))
        for i in range(FRAMES):
            tile = (work/f"tile-{i}-0.bin").read_bytes()
            pos = stream.tell()
            write_frame(stream, i, [tile], len(tile))
            sizes.append(stream.tell() - pos - 12)
    with (recording/"camera-fpga-av1.ivf").open("rb") as hw, ivf.open("rb") as model:
        hw.seek(32)
        model.seek(44)
        size, _ = struct.unpack("<IQ", hw.read(12))
        if size != sizes[0] or hw.read(size) != model.read(size):
            raise ValueError("First AV1 keyframe differs from recorded hardware")
    subprocess.run(FF + ["-c:v", "libdav1d", "-i", ivf] + OUT + [decoded], check=True)
    if file_hash(decoded) != file_hash(work/"tile-recon.i420"):
        raise ValueError("Decoded AV1 pixels differ from the reference encoder")
    visible = work/"visible.i420"
    q.HOST["crop_i420"](decoded, visible, 1920, 1080, 1920, 1088, FRAMES)
    return dict(codec="SU65 intra AV1 model", qindex=80, oracle_sha256=file_hash(work/"sweep"),
                first_packet_matches_hardware=True, **score(ref, visible, sizes))


def jpeg(ref, quality):
    work = ref.parent / str(quality)
    work.mkdir()
    pattern, decoded = work/"%03d.jpg", work/"decoded.i420"
    # Use conventional full-range JPEG and explicitly undo the conversion
    # before comparison with the studio-range BT.709 camera output.
    forward = "scale=in_color_matrix=bt709:out_color_matrix=bt601:in_range=tv:out_range=pc"
    reverse = "scale=in_color_matrix=bt601:out_color_matrix=bt709:in_range=pc:out_range=tv"
    subprocess.run(FF + ["-f", "rawvideo", "-video_size", "1920x1080", "-framerate", str(FPS),
                         "-pixel_format", "yuv420p", "-i", ref, "-vf", forward,
                         "-c:v", "mjpeg", "-threads:v", "1", "-pix_fmt", "yuvj420p",
                         "-q:v", str(quality), "-huffman", "default", "-start_number", "0", pattern],
                   check=True)
    tables, sizes = set(), []
    for path in sorted(work.glob("*.jpg")):
        data = path.read_bytes()
        if not (data.startswith(b"\xff\xd8") and data.endswith(b"\xff\xd9") and
                data.count(b"\xff\xc0") == data.count(b"\xff\xda") == data.count(b"\xff\xc4") == 1):
            raise ValueError("Expected one baseline JPEG scan with explicit fixed tables")
        start = data.index(b"\xff\xc4") + 2
        tables.add(data[start:start+int.from_bytes(data[start:start+2], "big")])
        sizes.append(len(data))
    if len(tables) != 1:
        raise ValueError("Huffman tables vary across frames")
    subprocess.run(FF + ["-framerate", str(FPS), "-start_number", "0", "-i", pattern,
                         "-vf", reverse] + OUT + [decoded], check=True)
    return dict(codec="FFmpeg MJPEG", q=quality, dht_sha256=hashlib.sha256(tables.pop()).hexdigest(),
                **score(ref, decoded, sizes))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("recording", type=Path,
                        help="Folder with manifest.json, reference.i420 and camera-fpga-av1.ivf")
    recording = parser.parse_args().recording.resolve()
    meta = json.loads((recording/"manifest.json").read_text())["frames"][:FRAMES]
    first = meta[0]["frame_id"]
    if [(m["frame_id"], m["reference_offset"]) for m in meta] != [
            (first + i, RAW * i) for i in range(FRAMES)]:
        raise ValueError("Nonconsecutive sensor frames")
    with TemporaryDirectory() as tmp:
        ref = Path(tmp)/"reference.i420"
        q.HOST["crop_i420"](recording/"reference.i420", ref, 1920, 1080, 1920, 1088, FRAMES)
        with ThreadPoolExecutor(3) as pool:
            jobs = [pool.submit(av1, ref, recording)]
            jobs += [pool.submit(jpeg, ref, v) for v in (2, 3, 4, 6, 8, 12, 31)]
            results = [job.result() for job in jobs]
        if len({r["dht_sha256"] for r in results[1:]}) != 1:
            raise ValueError("JPEG Huffman table changed")
        print(json.dumps(dict(source="reference.i420",
                              sensor_ids=[first, first+FRAMES-1], frames=FRAMES, nominal_fps=FPS,
                              visible="1920x1080 yuv420p BT.709 limited", visible_sha256=file_hash(ref),
                              jpeg="BT.601 full range 4:2:0, fixed default Huffman, one scan per image",
                              bitrate="Complete JPEGs or native AV1 packets excluding IVF",
                              model=MODEL, ffmpeg=subprocess.check_output([FFMPEG, "-version"],
                              text=True).splitlines()[0], results=results), indent=2))


if __name__ == "__main__":
    main()
