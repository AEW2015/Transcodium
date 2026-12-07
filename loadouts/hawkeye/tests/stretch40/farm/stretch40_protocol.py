"""Pinned wire, firmware and routed-image checks for the two HawkEye 40 Hz profiles."""

from decimal import Decimal
from hashlib import sha256
import json
import re
from struct import Struct


BDF = "0000:02:00.0"
DEVICE = "10AX048E4F29E3SG"
KERNEL_RELEASE = "5.14.0-687.65.1.el9_8.x86_64"
MODULE_SHA256 = "1459111d152ea32dde4b1ad562cd5324eda5d7829c67523384abd0e05a60c368"
MODULE_BUILD_ID = "ba92fb86e854feb2a1ff9fe6dd48e1afd1404a8c"
BUILD_NOTE = bytes.fromhex("040000001400000003000000474e5500" + MODULE_BUILD_ID)
FIRMWARE_DIR = "hawkeye-payload/stretch40-1459111d152ea32d"
FPS = 40
SECONDS = 600
PICTURES = FPS * SECONDS
GROUP = 6
PERIOD_NS = 25_000_000
STOP_NS = (SECONDS + 60) * 1_000_000_000
HEADER = Struct("<8sIIQQ")
RECORD = Struct("<II5Q")
FIRMWARE_HEADER = Struct("<8s6I6I")
TIMING_CLASSES = ("Setup", "Hold", "Recovery", "Removal", "Minimum Pulse Width")
PROFILES = {
    "held-out": {"filename": "prores-av1-6.hwp", "firmware_bytes": 5848950,
                 "firmware_sha256": "a96e949ecb908fabd52425cb6e715846e1e667cf0c1604da81784593854f3132",
                 "capture_bytes": 47856032, "high_detail": False},
    "high-detail": {"filename": "prores-av1-high-detail-6.hwp", "firmware_bytes": 15599062,
                    "firmware_sha256": "510e394576fc2456a14706f864a842fc486940082e92d3af55d5d2889dea55a9",
                    "capture_bytes": 108568032, "high_detail": True},
}


def digest(data):
    return sha256(data).hexdigest()


def is_digest(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def require(condition, message):
    if not condition:
        raise ValueError(message)


def firmware_name(profile):
    return f"{FIRMWARE_DIR}/{PROFILES[profile]['filename']}"


def firmware_assets(data, profile):
    approved = PROFILES[profile]
    require(len(data) == approved["firmware_bytes"] and digest(data) == approved["firmware_sha256"],
            "firmware extent or SHA-256 differs from this fixed profile")
    magic, *sizes = FIRMWARE_HEADER.unpack_from(data)
    require(magic == b"HWPFX001" and FIRMWARE_HEADER.size + sum(sizes) == len(data), "invalid HWPFX001 header")
    require(all(0 < n <= 0x003fff80 for n in sizes[:GROUP]) and all(0 < n <= 0x10000 for n in sizes[GROUP:]),
            "firmware picture exceeds its payload aperture")
    expected_bytes = HEADER.size + PICTURES * RECORD.size + PICTURES // GROUP * sum(sizes[GROUP:])
    require(expected_bytes == approved["capture_bytes"], "firmware does not yield the approved capture extent")
    assets = []
    raw = memoryview(data)
    offset = FIRMWARE_HEADER.size
    for input_bytes, output_bytes in zip(sizes[:GROUP], sizes[GROUP:]):
        output = offset + input_bytes
        end = output + output_bytes
        assets.append((raw[offset:output], raw[output:end]))
        offset = end
    return assets


def capture_window_valid(start, drained):
    return (type(start) is int and type(drained) is int and
            0 < start and start + (PICTURES - 1) * PERIOD_NS < drained <= start + STOP_NS)


def capture_header(data, profile, window=None):
    require(len(data) == PROFILES[profile]["capture_bytes"], "capture extent differs from fixed 40 Hz workload")
    magic, count, group, start, drained = HEADER.unpack_from(data)
    require(magic == b"HWPTR040" and count == PICTURES and group == GROUP,
            "expected 24,000 HWPTR040 pictures from the six-picture group")
    require(capture_window_valid(start, drained),
            "invalid monotonic 600-second capture window")
    if window is not None:
        require(window[0] <= start < drained <= window[1], "capture does not belong to this module insertion")
    return start, drained


def capture_rows(data, assets, profile, window=None):
    start, drained = capture_header(data, profile, window)
    cursor = HEADER.size
    raw = memoryview(data)
    previous_up = previous_submit = previous_fence = previous_done = start
    retired = [start, start]
    for index in range(PICTURES):
        tag, size, uploaded, submitted, fenced, done, upload_started = RECORD.unpack_from(raw, cursor)
        cursor += RECORD.size
        fixture_index = index % GROUP
        parity = index & 1
        packet, expected = assets[fixture_index]
        require(tag == index and size == len(expected) and cursor + size <= len(raw),
                f"wrong tag or extent at picture {index}")
        encoded = raw[cursor:cursor + size]
        require(encoded == expected, f"encoded oracle differs at picture {index}")
        release = start + index * PERIOD_NS
        require(max(release, retired[parity], previous_up) <= upload_started <= uploaded <= submitted <= fenced <= done
                and submitted >= previous_submit and fenced >= previous_fence and previous_done < done <= drained,
                f"invalid duplex boundaries at picture {index}")
        retired[parity] = done
        previous_up, previous_submit, previous_fence, previous_done = uploaded, submitted, fenced, done
        cursor += size
        yield (index, fixture_index, packet, encoded, release, upload_started, uploaded, submitted, fenced, done)
    require(cursor == len(raw), "capture has trailing bytes")


def validate_capture(data, assets, profile, window=None):
    for _ in capture_rows(data, assets, profile, window):
        pass
    return capture_header(data, profile, window)


def audit_timing(sof_sha, revision, fit, sta, timing):
    reviewed = json.loads(timing)
    require(is_digest(sof_sha) and re.fullmatch(r"[A-Za-z0-9_]+", revision), "invalid SOF identity")
    require(reviewed.get("routed_timing_pass") is True and reviewed.get("sof_sha256") == sof_sha and
            reviewed.get("fit_summary_sha256") == digest(fit) and reviewed.get("sta_summary_sha256") == digest(sta),
            "reviewed timing receipt must bind the exact SOF, successful fit and routed STA summaries")
    fit_text = fit.decode()
    expected_fields = {"Family": "Arria 10", "Device": DEVICE, "Revision Name": revision,
                       "Top-level Entity Name": revision, "Timing Models": "Final"}
    for field, expected in expected_fields.items():
        require(re.findall(rf"^{re.escape(field)}\s*:\s*(\S[^\n]*?)\s*$", fit_text, re.M) == [expected],
                f"unexpected Fitter {field}")
    require(re.findall(r"^Fitter Status\s*:\s*(\S+)", fit_text, re.M) == ["Successful"],
            "the exact HawkEye image lacks a successful fit")
    text = sta.decode()
    require("Timing Analyzer Summary" in text, "missing TimeQuest summary")
    blocks = re.split(r"^Type\s*:[ \t]*", text, flags=re.M)[1:]
    counts = {name: 0 for name in TIMING_CLASSES}
    for block in blocks:
        kind, _, fields = block.partition("\n")
        values = re.findall(r"^Slack\s*:[ \t]*(-?\d+\.\d+)[ \t]*$", fields, re.M)
        require(len(values) == 1 and Decimal(values[0]) >= 0, f"missing or negative routed slack for {kind}")
        timing_class = next((name for name in TIMING_CLASSES if kind.startswith(name + " ")), None)
        if timing_class is not None:
            counts[timing_class] += 1
            totals = re.findall(r"^TNS\s*:[ \t]*(-?\d+\.\d+)[ \t]*$", fields, re.M)
            require(len(totals) == 1 and Decimal(totals[0]) == 0, f"missing or nonzero routed TNS for {kind}")
    require(all(counts.values()), "TimeQuest must cover setup, hold, recovery, removal and pulse width")
    return counts


def build_permit(sof_sha, revision, fit, sta, timing):
    counts = audit_timing(sof_sha, revision, fit, sta, timing)
    return {"kernel_release": KERNEL_RELEASE, "module_sha256": MODULE_SHA256,
            "module_build_id": MODULE_BUILD_ID, "sof_sha256": sof_sha, "revision": revision,
            "fit_summary_sha256": digest(fit), "sta_summary_sha256": digest(sta),
            "routed_timing_pass": True, "routed_timing_receipt_sha256": digest(timing),
            "timing_row_counts": counts, "profiles": PROFILES}


def profile_identity(permit, profile):
    return {"bdf": BDF, "sof_sha256": permit["sof_sha256"], "kernel_release": KERNEL_RELEASE,
            "module_sha256": MODULE_SHA256, "module_build_id": MODULE_BUILD_ID,
            "firmware_sha256": PROFILES[profile]["firmware_sha256"], "routed_timing_pass": True,
            "routed_timing_receipt_sha256": permit["routed_timing_receipt_sha256"],
            "fit_summary_sha256": permit["fit_summary_sha256"], "sta_summary_sha256": permit["sta_summary_sha256"],
            "fixture": profile, "seconds": SECONDS, "fps": FPS, "picture_count": PICTURES,
            "bytes": PROFILES[profile]["capture_bytes"]}
