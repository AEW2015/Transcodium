"""Prepare unchanged ProRes packets and the stock-decoded I420 oracle."""

import argparse
import json
from pathlib import Path
import subprocess

from fixtures import FFMPEG, scale_nv12
from prepare_capture import HEIGHT, LUMA, WIDTH, prores_nv12


def prepare(movie, output, frames=3):
    if frames < 3:
        raise ValueError("The joined test requires at least three source pictures")
    info = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-select_streams", "v:0",
        "-show_entries", "stream=codec_name,profile,width,height,pix_fmt,field_order,avg_frame_rate:"
                         "packet=pos,size,pts,pts_time",
        "-show_packets", "-of", "json", str(movie),
    ]))
    stream, = info["streams"]
    if (stream["codec_name"], stream["width"], stream["height"], stream["pix_fmt"], stream["field_order"]) != (
        "prores", WIDTH, HEIGHT, "yuv422p10le", "progressive"
    ):
        raise ValueError("Expected progressive UHD 10-bit ProRes 4:2:2")
    packets = info["packets"][:frames]
    if len(packets) != frames:
        raise ValueError(f"Requested {frames} pictures, found {len(packets)}")
    output.mkdir(parents=True, exist_ok=False)
    with movie.open("rb") as source:
        for index, descriptor in enumerate(packets):
            size = int(descriptor["size"])
            if not 36 <= size < 4 * 1024 * 1024:
                raise ValueError("Compressed packet is outside the test input slot")
            source.seek(int(descriptor["pos"]))
            packet = source.read(size)
            if len(packet) != size or packet[4:8] != b"icpf" or int.from_bytes(packet[:4], "big") != size:
                raise ValueError("Invalid ProRes packet")
            (output / f"packet-{index}.icpf").write_bytes(packet)

    first = (output / "packet-0.icpf").read_bytes()
    picture_start = 8 + int.from_bytes(first[8:10], "big")
    picture_end = picture_start + int.from_bytes(first[picture_start+1:picture_start+5], "big")
    if not picture_start < picture_end <= len(first) or len(first) - picture_end > 3 or any(first[picture_end:]):
        raise ValueError("Unexpected ProRes picture padding")
    corrupt_atom = bytearray(first[:24])
    corrupt_atom[4] = 0
    (output / "reject.icpf").write_bytes(corrupt_atom)
    if picture_end == len(first):
        corrupt_padding = (len(first)+1).to_bytes(4, "big") + first[4:] + b"\x01"
    else:
        corrupt_padding = first[:-1] + b"\x01"
    (output / "reject-late.icpf").write_bytes(corrupt_padding)

    command = FFMPEG + ["-v", "error", "-threads", "2", "-c:v", "prores", "-i", str(movie), "-map", "0:v:0",
                        "-frames:v", str(frames), "-threads", "2", "-pix_fmt", "yuv422p10le", "-f", "rawvideo", "-"]
    with (output / "reference.i420").open("wb") as oracle, subprocess.Popen(
        command, stdout=subprocess.PIPE
    ) as decoder:
        try:
            for index in range(1, frames + 1):
                raw = decoder.stdout.read(LUMA * 4)
                if len(raw) != LUMA * 4:
                    raise ValueError("Short stock ProRes decode")
                scaled = scale_nv12(prores_nv12(raw), WIDTH, HEIGHT)
                y_size = LUMA // 4
                uv = scaled[y_size:]
                oracle.write(scaled[:y_size])
                oracle.write(uv[::2])
                oracle.write(uv[1::2])
                if frames > 3 and (index % 10 == 0 or index == frames):
                    print(f"PRORES_SCALE_READY frames={index}/{frames}", flush=True)
            if decoder.stdout.read(1) or decoder.wait():
                raise ValueError("Stock decoder failed the ProRes fixture")
        finally:
            if decoder.poll() is None:
                decoder.kill()
    (output / "source.json").write_text(json.dumps({
        "movie": movie.name,
        "stream": stream,
        "available_packets": len(info["packets"]),
        "packets": packets,
    }, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("movie", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--frames", type=int, default=3)
    args = parser.parse_args()
    prepare(args.movie, args.output, args.frames)
