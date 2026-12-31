"""Index original ProRes packets and mux the H.265 video without re-encoding it."""
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
import json
from pathlib import Path
import shutil
import subprocess

from .device import MAX_INPUT


SIZES = (3840, 2160)
RATES = {Fraction(30), Fraction(30000, 1001)}
PRORES_HEADER_BYTES = 28
MIN_PACKET_BYTES = 36
AUDIO_TIMELINE_FIELDS = "stream=codec_name,time_base,start_pts,duration_ts,sample_rate"
BT709_COLOR_DESCRIPTION = b"\x01\x01\x01"


@dataclass(frozen=True)
class Packet:
    offset: int
    size: int


@dataclass(frozen=True)
class Clip:
    rate: Fraction
    packets: tuple[Packet, ...]
    start: Fraction
    audio: tuple[str, ...]


def probe(tool, source, *args):
    result = subprocess.run([tool, "-v", "error", "-protocol_whitelist", "file,pipe",
                             *args, "-of", "json", str(source)],
                            capture_output=True, text=True, timeout=120)
    if result.returncode:
        raise ValueError(result.stderr.strip() or "media inspection failed")
    return json.loads(result.stdout)


def inspect(source, ffprobe):
    tracks = probe(ffprobe, source, "-f", "mov", "-enable_drefs", "0",
                   "-show_entries", "stream=codec_type,codec_name,codec_tag_string,width,height,pix_fmt,"
                                    "field_order,avg_frame_rate,time_base").get("streams", [])
    row = next((track for track in tracks if track.get("codec_type") == "video"), None)
    if row is None:
        raise ValueError("the file has no video track")
    audio = tuple(track["codec_name"] for track in tracks if track.get("codec_type") == "audio")
    if (row.get("codec_name"), row.get("codec_tag_string"), row.get("width"), row.get("height"),
            row.get("pix_fmt"), row.get("field_order")) != (
            "prores", "apcs", *SIZES, "yuv422p10le", "progressive"):
        raise ValueError("select a progressive 3840 × 2160 ProRes 422 LT MOV")
    rate = Fraction(row["avg_frame_rate"])
    time_base = Fraction(row["time_base"])
    if rate not in RATES:
        raise ValueError("source frame rate must be 29.97 or 30 fps")
    rows = probe(ffprobe, source, "-f", "mov", "-enable_drefs", "0", "-select_streams", "v:0", "-show_packets",
                 "-show_entries", "packet=pts,dts,duration,pos,size,flags").get("packets", [])
    if not rows:
        raise ValueError("the video track contains no frames")

    packets = []
    size_on_disk = source.stat().st_size
    expected_pts = int(rows[0]["pts"])
    previous_end = 0
    for i, packet in enumerate(rows):
        try:
            pts, dts, ticks, offset, length = (int(packet[k]) for k in ("pts", "dts", "duration", "pos", "size"))
        except (KeyError, ValueError) as error:
            raise ValueError(f"frame {i + 1} lacks complete packet metadata") from error
        if (pts != dts or pts != expected_pts or ticks * time_base * rate != 1
                or not packet.get("flags", "").startswith("K")
                or not MIN_PACKET_BYTES <= length <= MAX_INPUT or offset < previous_end
                or offset + length > size_on_disk):
            raise ValueError(f"frame {i + 1} falls outside the supported camera packet profile")
        expected_pts = pts + ticks
        previous_end = offset + length
        packets.append(Packet(offset, length))
    with source.open("rb") as stream:
        for index, packet in enumerate(packets, start=1):
            stream.seek(packet.offset)
            try:
                check_packet_header(stream.read(PRORES_HEADER_BYTES), packet.size)
            except ValueError as error:
                raise ValueError(f"frame {index} {error}") from error
    return Clip(rate, tuple(packets), int(rows[0]["pts"]) * time_base, audio)


def check_packet_header(header, packet_size):
    header_size = int.from_bytes(header[8:10], "big")
    if (len(header) < PRORES_HEADER_BYTES or int.from_bytes(header[:4], "big") != packet_size
            or header[4:8] != b"icpf" or not 20 <= header_size <= packet_size - 16):
        raise ValueError("has an invalid UHD ProRes header")
    picture_flags = header[20]
    if (header[11] > 1 or header[16:20] != b"\x0f\x00\x08\x70"
            or picture_flags & 0xc0 != 0x80 or picture_flags & 0x0c
            or header[25] & 0x0f or header[21] & 0x0f not in {0, 5}):
        raise ValueError("has an unsupported UHD ProRes frame layout")
    if header[22:25] != BT709_COLOR_DESCRIPTION:
        raise ValueError("must declare BT.709 primaries, transfer, and matrix in its ProRes header")
    matrix_flags = header[27] & 0x03
    if header_size < 20 + 64 * (bool(matrix_flags & 0x01) + bool(matrix_flags & 0x02)):
        raise ValueError("has a truncated ProRes quantization matrix")


def load_packet(stream, packet):
    stream.seek(packet.offset)
    data = stream.read(packet.size)
    if len(data) != packet.size:
        raise ValueError("an indexed packet does not contain its original UHD ProRes frame")
    check_packet_header(data, packet.size)
    return data


def ensure_disk_space(directory, pictures, max_frame):
    # The elementary stream and final MP4 coexist during muxing.
    expected_bytes = 2 * pictures * max_frame
    if shutil.disk_usage(directory).free < expected_bytes:
        raise OSError("there is insufficient scratch disk space for the H.265 stream and its MP4")


def mux_command(ffmpeg, elementary, source, output, clip):
    duration = int(30000 / clip.rate)
    ticks = f"{duration}/(30000*TB)"
    cmd = [ffmpeg, "-nostdin", "-hide_banner", "-v", "error", "-xerror", "-copyts",
           "-protocol_whitelist", "file,pipe", "-f", "hevc", "-i", str(elementary)]
    if clip.audio:
        audio_offset = -Decimal(clip.start.numerator) / Decimal(clip.start.denominator)
        cmd.extend(["-protocol_whitelist", "file,pipe", "-f", "mov", "-enable_drefs", "0",
                    "-itsoffset", f"{audio_offset:.9f}", "-i", str(source)])
    cmd.extend(["-map", "0:v:0", "-c:v", "copy", "-tag:v", "hvc1",
                "-bsf:v", f"setts=pts=N*{ticks}:dts=N*{ticks}:duration={ticks}"])
    if clip.audio:
        cmd.extend(["-map", "1:a", "-c:a", "aac"])
        for index, codec in enumerate(clip.audio):
            if codec == "aac":
                cmd.extend([f"-c:a:{index}", "copy"])
    cmd.extend(["-avoid_negative_ts", "disabled", "-video_track_timescale", "30000",
                "-movflags", "+faststart", "-f", "mp4", str(output)])
    return cmd


def mux(ffmpeg, ffprobe, elementary, source, output, clip):
    cmd = mux_command(ffmpeg, elementary, source, output, clip)
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    if result.returncode:
        raise ValueError(result.stderr.strip() or "could not mux the H.265 output")
    return verify_mux(ffprobe, source, output, clip)


def verify_mux(ffprobe, source, output, clip):
    duration = int(30000 / clip.rate)
    metadata = probe(ffprobe, output, "-select_streams", "v:0", "-show_entries",
                     "packet=pts,dts,duration:stream=codec_name,codec_tag_string,width,height,time_base,avg_frame_rate")
    streams = metadata.get("streams", [])
    if len(streams) != 1:
        raise ValueError("output does not contain one video stream")
    video = streams[0]
    if (video.get("codec_name"), video.get("codec_tag_string"), video.get("width"), video.get("height"),
            video.get("time_base"), Fraction(video.get("avg_frame_rate", 0))) != (
            "hevc", "hvc1", 1920, 1080, "1/30000", clip.rate):
        raise ValueError("output does not match the expected rate, codec, or dimensions")
    packets = metadata.get("packets", [])
    if len(packets) != len(clip.packets) or any(
        (row.get("pts"), row.get("dts"), row.get("duration")) != (i * duration, i * duration, duration)
        for i, row in enumerate(packets)
    ):
        raise ValueError("output timestamps or frame count differ from the source cadence")
    if not clip.audio:
        return []
    source_tracks = probe(ffprobe, source, "-f", "mov", "-enable_drefs", "0",
                          "-select_streams", "a", "-show_entries", AUDIO_TIMELINE_FIELDS).get("streams", [])
    audio_tracks = probe(ffprobe, output, "-select_streams", "a",
                         "-show_entries", AUDIO_TIMELINE_FIELDS).get("streams", [])
    if tuple(row.get("codec_name") for row in source_tracks) != clip.audio or [
        row.get("codec_name") for row in audio_tracks
    ] != ["aac"] * len(clip.audio):
        raise ValueError("output must contain one AAC track per source audio track")
    return verify_audio_timeline(source_tracks, audio_tracks, clip.start)


def verify_audio_timeline(source_tracks, output_tracks, video_start):
    offsets = []
    for index, (source, output) in enumerate(zip(source_tracks, output_tracks), start=1):
        source_base = Fraction(source["time_base"])
        output_base = Fraction(output["time_base"])
        source_start = int(source["start_pts"]) * source_base - video_start
        source_end = source_start + int(source["duration_ts"]) * source_base
        output_start = int(output["start_pts"]) * output_base
        output_end = output_start + int(output["duration_ts"]) * output_base
        # MP4 edit lists use the movie timescale. AAC conversion may add one access unit.
        tolerance = Fraction(1, 1000)
        if source["codec_name"] != "aac":
            tolerance += Fraction(1024, int(output["sample_rate"]))
        if abs(source_start - output_start) > tolerance or abs(source_end - output_end) > tolerance:
            raise ValueError(f"audio track {index} start or end offset differs from the source")
        offsets.append({"source_start": str(source_start), "source_end": str(source_end),
                        "output_start": str(output_start), "output_end": str(output_end)})
    return offsets
