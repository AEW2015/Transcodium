"""Source identities and fixture checks for the sixty original Blackmagic pictures."""

import json

from replay_wide_av1_transport import digest


COUNT = 60
BASE = "b85a2c5f4b87ad20d4645ff92b0f744fe36469adae2ba1bfd943ebbec3162499"
COORDINATE_BASE = "d7a3a319a665d4f9bf14e1f5b7f32efe126174db406b7f2fbcf1c3e0e969a9eb"
TRANSPORT_BASE = "c011e7faf34130211bf47fc29af51607467aff7233debde99d7ad6744ce87b5a"
PARENTS = {BASE: "cb064258e0e320ce2f7f392881608811dc2966348c21040116970ad8b5dc3396",
           COORDINATE_BASE: BASE, TRANSPORT_BASE: COORDINATE_BASE}
INPUT_MANIFEST_SHA = "38ef8473290622abedb9ffc0c0f77aaa2f742863232e3ccf45d22febaa5e3d0b"
SOURCE_CLIP_SHA = "c5db7a63f1e9ef1b6cd6462f660b1cb4808d06aa6f01efe09488b4b4db2da35b"
SCALER_CAPTURE_SHA = "3bcc1e7bf6c62f99edbdeabf78af06f687afb2c6910e361b66b12651226f4cfd"
SIX_CAMERA_ORACLE_SHA = "94f9747d37d6c5b7e3033c51cfbbe73647fe3d4f288a83b287e7ddfdaccc3ecf"
WRITER_SHA = "41354a6acdf1446298f26306e38bb6d2e9f18a64dfcb68006667d550d7cc0595"


def checked_inputs(directory):
    path = directory / "input-manifest.json"
    if digest(path) != INPUT_MANIFEST_SHA:
        raise ValueError("expected the pinned sixty-picture Blackmagic packet manifest")
    manifest = json.loads(path.read_text())
    frames = manifest["frames"]
    timestamps = [[row["pts"], row["dts"], row["duration"]] for row in frames]
    if (manifest["source_sha256"] != SOURCE_CLIP_SHA or manifest["geometry"] != [3840, 2160]
            or manifest["time_base"] != "1/30000" or manifest["frame_rate"] != "30000/1001"
            or timestamps != [[index * 1001, index * 1001, 1001] for index in range(COUNT)]
            or not all(row["random_access"] for row in frames)):
        raise ValueError("the sixty original Blackmagic source frames or timestamps differ")
    packets = [{"bytes": row["input_bytes"], "sha256": row["input_sha256"]} for row in frames]
    if len({row["sha256"] for row in packets}) != COUNT:
        raise ValueError("the sixty-picture fixture must contain distinct packets")
    for index, row in enumerate(packets):
        packet = directory / f"frame-{index}.prores"
        if packet.stat().st_size != row["bytes"] or digest(packet) != row["sha256"]:
            raise ValueError(f"original Blackmagic packet {index} differs from the manifest")
    return packets, timestamps
