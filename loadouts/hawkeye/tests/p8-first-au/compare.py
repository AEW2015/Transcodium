#!/usr/bin/env python3
"""Compare fixed first-access-unit trace words against their exact fixture."""
from argparse import ArgumentParser
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path
import re

HERE = Path(__file__).resolve().parent
FIXTURE = HERE / "fixture/first-au.hevc"
FIXTURE_SHA256 = "09de935038dd195d3a9afc61dd21de7d80b404a7d46cb62e32e52114fced0055"
FIXTURE_BYTES = 1945
WORD_COUNTS = {21: 44, 22: 44, 23: 8}
TRACE_PROFILE = "hevc-avc-1080p-first-au-trace"
INVALID_PROFILE = "hevc-avc-1080p-first-invalid"
PROFILES = (TRACE_PROFILE, INVALID_PROFILE)
MODEL_CLASSES = (
    "both_match", "codec_read_differs", "stored_snapshot_unqualified",
    "descriptor_unqualified", "stored_snapshot_unqualified", "descriptor_unqualified",
    "stored_readback_differs",
)
PROBE_CASES = (
    ("duplicate", 0x00000000, 0x000000F0),
    ("wrong_keep", 0x00000000, 0x00000700),
    ("wrong_address", 0x00000020, 0x00000F00),
)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def pinned_fixture(path=FIXTURE):
    payload = path.read_bytes()
    require(len(payload) == FIXTURE_BYTES and sha256(payload).hexdigest() == FIXTURE_SHA256,
            "the input differs from the pinned 1,945-byte first access unit")
    return payload


def trace_rows(text, marker):
    captures = defaultdict(dict)
    for line in text.splitlines():
        if not line.startswith(marker + " "):
            continue
        fields = line.split()
        require(len(fields) == 5, f"malformed {marker} record")
        _, case, instance, address, value = fields
        key = int(instance), int(address, 16)
        words = captures[int(case)]
        require(key not in words, f"duplicate diagnostic read {key}")
        word = int(value, 16)
        require(0 <= word <= 0xFFFFFFFF, "diagnostic word does not fit 32 bits")
        words[key] = word
    return captures


def decode(text):
    captures = trace_rows(text, "P8_FIRST_AU")
    coverage = {(instance, address) for instance, count in WORD_COUNTS.items() for address in range(count)}
    require(captures and all(words.keys() == coverage for words in captures.values()), "incomplete diagnostic capture")
    return captures


def expected_words(data):
    require(len(data) == FIXTURE_BYTES, "unexpected access-unit extent")
    payload = data.ljust(61 * 32, b"\0")
    lines = [[int.from_bytes(payload[offset + lane:offset + lane + 4], "little")
              for lane in range(0, 32, 4)] for offset in range(0, len(payload), 32)]
    signatures = [0] * 8
    for line in lines:
        for lane, word in enumerate(line):
            current = signatures[lane]
            signatures[lane] = (((current << 1) | (current >> 31)) & 0xFFFFFFFF) ^ word
    return signatures + lines[0] + lines[1] + lines[-1]


def classify(words, data, expected_tag):
    stored, codec, descriptor = ([words[instance, address] for address in range(count)]
                                 for instance, count in WORD_COUNTS.items())
    require((stored[0], codec[0], stored[40], codec[40], descriptor[0]) ==
            (0x48454C31, 0x48454C31, 0x50385331, 0x50384431, 0x50385431), "diagnostic schema differs")
    target = expected_words(data)
    tag = (descriptor[4], descriptor[3], descriptor[2])
    bound_tag = tag == expected_tag and descriptor[1] == 0xE0000000 and descriptor[5] == len(data)
    stored_ready = (stored[1], stored[2], stored[3], stored[4], stored[41], stored[42]) == (
        0x8000003D, 0, 0, 61, 0xC00001E7, len(data))
    codec_ready = (codec[1], codec[2], codec[3], codec[4], codec[41], codec[42]) == (
        0x8000003D, 0x02000000, 1 << 10, 61, 0xC0000F7D, len(data))
    stored_exact = stored_ready and stored[8:40] == target
    codec_exact = codec_ready and codec[8:40] == target
    if not bound_tag:
        classification = "descriptor_unqualified"
    elif not stored_ready:
        classification = "stored_snapshot_unqualified"
    elif not codec_ready:
        classification = "codec_snapshot_unqualified"
    elif not stored_exact:
        classification = "stored_readback_differs"
    elif not codec_exact:
        classification = "codec_read_differs"
    else:
        classification = "both_match"
    return {
        "classification": classification,
        "tag": dict(zip(("generation", "stream_epoch", "sequence_id"), tag, strict=True)),
        "complete_bound_tag": bound_tag, "stored_qualified": stored_ready, "codec_qualified": codec_ready,
        "stored_matches_fixture": stored_exact, "codec_matches_fixture": codec_exact,
        "stored_changed_signature_lanes": [i for i in range(8) if stored[8 + i] != target[i]],
        "codec_changed_signature_lanes": [i for i in range(8) if codec[8 + i] != target[i]],
        "stored_prefix_tail_match": stored[16:40] == target[8:],
        "codec_prefix_tail_match": codec[16:40] == target[8:],
        "stored_used": bool(stored[41] & 0x80000000), "stored_complete": bool(stored[41] & 0x40000000),
        "stored_invalid": bool(stored[41] & 0x20000000), "stored_overwrite": bool(stored[41] & 0x10000000),
        "stored_words": stored[41] & 0x1FF, "codec_lines": codec[1] & 0x1FFFFFFF,
        "stager_status": codec[43], "framed_status": descriptor[6], "output_bytes": descriptor[7],
    }


def decode_first_invalid(words):
    require(words.keys() == {(21, address) for address in range(0x2C, 0x32)}, "incomplete first-invalid capture")
    schema, flags, offsets, keep, expected_keep, metadata = (words[21, index] for index in range(0x2C, 0x32))
    require(schema == 0x50384631, "first-invalid trace schema differs")
    if not flags & 0x80000000:
        require((flags, offsets, keep, expected_keep, metadata) == (0, 0, 0, 0, 0),
                "unlatched first-invalid trace contains metadata")
        return {"valid": False}
    require(flags & 0x70000000 and not flags & 0x07FFFE00 and offsets >> 22 == 0,
            "invalid first-fault reason or offset")
    candidate = bool(flags & 0x08000000)
    if not candidate:
        require(keep == metadata == (offsets & 0x7FF) == 0, "cutoff without a candidate contains stale metadata")
    return {
        "valid": True, "order_fault": bool(flags & 0x40000000), "cutoff_fault": bool(flags & 0x20000000),
        "overwrite_fault": bool(flags & 0x10000000), "candidate": candidate, "expected_word_index": flags & 0x1FF,
        "expected_line_offset": offsets >> 11, "observed_line_offset": offsets & 0x7FF, "observed_keep": keep,
        "expected_keep": expected_keep,
        "verify": {
            "return": bool(metadata & 0x80000000), "avalon_read_valid": bool(metadata & 0x40000000),
            "priority_accept": bool(metadata & 0x20000000), "readback_state": bool(metadata & 0x10000000),
            "pending_debt": bool(metadata & 0x08000000), "calibrated": bool(metadata & 0x04000000),
            "head": (metadata >> 22) & 15, "tail": (metadata >> 18) & 15, "send": (metadata >> 14) & 15,
            "count": (metadata >> 10) & 15, "pool_index": (metadata >> 7) & 7, "request_id": metadata & 127,
        },
    }


def compare_physical(text, data, expected_tag):
    evidence = decode(text)
    require(evidence.keys() == {0} and "P8_FIRST_AU_DUMP_PASS" in text.splitlines(),
            "the physical transcript must contain one complete tagged trace")
    tag_lines = re.findall(r"^P8_FIRST_AU_EXPECTED_TAG (\d+) (\d+) (\d+)$", text, re.M)
    require(tag_lines == [tuple(map(str, expected_tag))], "the capture tag does not match the reviewed campaign")
    result = classify(evidence[0], data, expected_tag)
    additional = trace_rows(text, "P8_FIRST_INVALID_RAW")
    if additional:
        require(additional.keys() == {0}, "unexpected first-invalid scenario")
        result["first_invalid"] = decode_first_invalid(additional[0])
    return result


def compare_upload(text, expected_context):
    context = re.findall(r"^P8_FIRST_INVALID_UPLOAD_CONTEXT (\d+) (\d+) (\d+)$", text, re.M)
    require(context == [tuple(map(str, expected_context))], "the upload context differs from the reviewed campaign")
    markers = re.findall(r"^P8_FIRST_INVALID_UPLOAD_PASS words=(\d+) cursor=(\d+) flags=0x([0-9a-f]{8})$", text, re.M)
    require(len(markers) == 1, "the upload snapshot did not finish")
    writes, cursor, flags = (int(markers[0][0]), int(markers[0][1]), int(markers[0][2], 16))
    require((1 <= writes <= 16 or writes == 487) and cursor == writes * 4 and flags & 0x30000000,
            "upload snapshot has an invalid host cursor or qualification flags")
    words = trace_rows(text, "P8_FIRST_INVALID_UPLOAD_RAW")
    require(words.keys() == {0}, "unexpected upload snapshot scenario")
    snapshot = decode_first_invalid(words[0])
    require(snapshot["valid"], "the first-invalid upload snapshot was not latched")
    return {"scope": "pre-submit upload observation", "upload_context": expected_context, "host_completed_writes": writes,
            "host_cursor_bytes": cursor, "stored_flags": f"0x{flags:08x}", "first_invalid": snapshot}


def compare_model(text, data, profile):
    require(profile in PROFILES, "unknown first-AU profile")
    evidence = decode(text)
    require(set(evidence) == set(range(7)) and "P8_FIRST_AU_NATIVE_MODEL_PASS" in text.splitlines(),
            "the complete seven-case model did not finish")
    cases = [classify(evidence[index], data, (8, 5, 0)) for index in range(7)]
    require(tuple(case["classification"] for case in cases) == MODEL_CLASSES, "prior model classifications changed")
    require(cases[1]["codec_changed_signature_lanes"] == [2] and cases[1]["codec_prefix_tail_match"],
            "the internal codec fault did not hit only the expected signature lane")
    require(cases[6]["stored_changed_signature_lanes"] == cases[6]["codec_changed_signature_lanes"] == [2],
            "the modeled stored-data fault did not reach both signatures")
    result = {"scope": "bounded Bank A RTL model", "fixture_sha256": FIXTURE_SHA256,
              "legacy_csr_words": sum(map(len, evidence.values())), "cases": cases}
    if profile == INVALID_PROFILE:
        rows = re.findall(
            r"^P8_FIRST_INVALID_CASE scenario=(\d+) flags=([0-9a-f]{8}) reason=([0-9a-f]{8}) "
            r"offsets=([0-9a-f]{8}) actual_keep=([0-9a-f]{8}) expected_keep=([0-9a-f]{8}) verify_meta=([0-9a-f]{8})$",
            text, re.M)
        require([int(row[0]) for row in rows] == list(range(3)), "incomplete first-invalid directed cases")
        directed = {}
        for row, (label, offset, keep) in zip(rows, PROBE_CASES, strict=True):
            fault = tuple(int(value, 16) for value in row[1:])
            require(fault == (0x20000002, 0xC8000002, offset, keep, 0x00000F00, 0xDC04447F),
                    f"first-invalid sample differs in {label}")
            directed[label] = decode_first_invalid(dict(zip(
                [(21, address) for address in range(0x2C, 0x32)], (0x50384631, *fault[1:]), strict=True)))
        legacy = re.findall(r"^P8_FIRST_INVALID_LEGACY scenario=(\d+) reason=([0-9a-f]{8})$", text, re.M)
        require([(int(case), int(flags, 16)) for case, flags in legacy] ==
                [(index, {2: 0x980001E7, 4: 0xA00001E6}.get(index, 0)) for index in range(7)],
                "clean, overwrite, cutoff or data-only fault changed")
        result["first_invalid_cases"] = directed
    return result


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("--fixture", type=Path, default=FIXTURE)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--model", choices=PROFILES)
    mode.add_argument("--tag", nargs=3, type=int, metavar=("GENERATION", "STREAM_EPOCH", "SEQUENCE"))
    mode.add_argument("--upload-tag", nargs=3, type=int, metavar=("GENERATION", "STREAM_EPOCH", "SEQUENCE"),
                      help="score the first pre-submit upload snapshot using the planned descriptor context")
    args = parser.parse_args()
    try:
        payload = pinned_fixture(args.fixture)
        text = args.capture.read_text()
        if args.model:
            proof = compare_model(text, payload, args.model)
        elif args.upload_tag:
            proof = compare_upload(text, tuple(args.upload_tag))
        else:
            proof = compare_physical(text, payload, tuple(args.tag))
    except (OSError, ValueError) as error:
        parser.exit(1, f"{parser.prog}: {error}\n")
    print(json.dumps(proof, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
