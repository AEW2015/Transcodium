#!/usr/bin/env python3
"""Check the short-term DPB, default lists and fenced retirement."""

import argparse
from collections import Counter
from dataclasses import dataclass
from hashlib import file_digest, sha256
import itertools
import json
from pathlib import Path
import re
import runpy
import shutil
import subprocess


HERE = Path(__file__).resolve().parent
RTL = HERE / "avc_uhd_reference_pictures.sv"
TESTBENCH = HERE / "reference_tb.cpp"
EXPECTED = HERE / "comparison.json"
SONY_SHA256 = "9343f4e3b636fe0f972086d8b4d804793d05a231d959b0ad085b1fa8b8c1a298"
P, B, I = range(3)
DECODED, FAILED, UNFENCED, WRONG_TAG = range(4)
FRAME_NUM_MODULUS = 16
STOCK_NAL = re.compile(r"\[h264 @ (0x[0-9a-f]+)\] nal_unit_type: 9\(AUD\)")
STOCK_REF = re.compile(r"\d+ fn:(\d+) poc:(-?\d+) 0x[0-9a-f]+$")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    with path.open("rb") as source:
        return file_digest(source, "sha256").hexdigest()


def field(text, key):
    return [int(value) for value in re.findall(rf"\s{key}\s+[01]+ = (-?\d+)", text)]


@dataclass(frozen=True)
class Picture:
    surface: int
    frame_num: int
    poc: int
    slice_type: int
    reference: bool = False
    idr: bool = False
    admitted: bool = True


def picture_number(reference, frame_num):
    return reference.frame_num if reference.frame_num <= frame_num else reference.frame_num - FRAME_NUM_MODULUS


def default_heads(dpb, current):
    if current.slice_type == I:
        return None, None
    if current.slice_type == P:
        return max(dpb, key=lambda reference: picture_number(reference, current.frame_num)), None
    past = sorted((reference for reference in dpb if reference.poc < current.poc), key=lambda reference: -reference.poc)
    future = sorted((reference for reference in dpb if reference.poc > current.poc), key=lambda reference: reference.poc)
    list0, list1 = past + future, future + past
    if list0 == list1 and len(list1) > 1:
        list1[0], list1[1] = list1[1], list1[0]
    return list0[0], list1[0]


class Vectors:
    def __init__(self):
        self.rows = []
        self.dpb = []
        self.stats = Counter()
        self.pending = None
        self.tag = 2000

    def row(self, code, *fields):
        self.rows.append(" ".join([code, *(str(value) for value in fields)]))

    def reset(self):
        self.row("X")
        self.dpb.clear()
        self.pending = None

    def submit(self, current, error=False, delay=0):
        require(self.pending is None, "oracle still owns a picture")
        self.tag += 1
        if error:
            l0, l1 = None, None
        else:
            l0, l1 = default_heads(self.dpb, current)
            self.pending = current
            if current.slice_type == B:
                sides = [ref.poc < current.poc for ref in self.dpb]
                name = "one_reference" if len(sides) == 1 else "two_past" if all(sides) else "two_future" if not any(sides) else "straddles"
                self.stats[f"b_{name}"] += 1
        self.stats["plans"] += 1
        self.stats["rejected_plans"] += int(error)
        flags = int(current.reference) | int(current.idr) << 1 | int(current.admitted) << 2
        self.row("P", self.tag, current.surface, current.frame_num, current.poc, current.slice_type, flags,
                 int(error), int(l0 is not None) | int(l1 is not None) << 1,
                 l0.surface if l0 else 0, l0.poc if l0 else 0,
                 l1.surface if l1 else 0, l1.poc if l1 else 0, delay)

    def finish(self, status=DECODED):
        require(self.pending is not None, "oracle has no outstanding picture")
        current = self.pending
        tag = self.tag + 3 if status == WRONG_TAG else self.tag
        retired = []
        published = status == DECODED and current.reference
        if published:
            if current.idr:
                retired = [reference.surface for reference in self.dpb]
                self.dpb.clear()
                self.stats["idr_publications"] += 1
                self.stats["idr_retirements"] += len(retired)
            elif len(self.dpb) == 2:
                oldest = min(self.dpb, key=lambda ref: picture_number(ref, current.frame_num))
                self.dpb.remove(oldest)
                retired.append(oldest.surface)
                self.stats["sliding_window_evictions"] += 1
            self.dpb.append(current)
            self.stats["reference_publications"] += 1
        resume = status in (UNFENCED, WRONG_TAG)
        if not resume:
            self.pending = None
        self.stats["completion_events"] += 1
        self.stats[f"completion_status_{status}"] += 1
        self.row("F", tag, int(status != FAILED), int(status != UNFENCED), status,
                 current.surface if status != WRONG_TAG else 0, int(published), (1 << len(retired)) - 1,
                 *(retired + [0] * (2 - len(retired))), int(resume))

    def picture(self, current):
        self.submit(current)
        self.finish()


def directed_vectors():
    test = Vectors()
    first = Picture(0, 0, 0, I, True, True)
    test.submit(Picture(9, 1, 2, P), error=True)
    test.submit(Picture(1, 0, 0, I, True, True, False), error=True)
    test.submit(Picture(1, 0, 0, I, False, True), error=True)
    test.submit(Picture(1, 1, 0, I, True, True), error=True)
    test.submit(Picture(1, 0, 1, I, True, True), error=True)
    test.submit(Picture(1, 0, 0, 3, True, True), error=True)
    test.submit(first, delay=3)
    test.finish(WRONG_TAG)
    test.finish(UNFENCED)
    test.finish(FAILED)
    test.submit(Picture(9, 1, 2, P), error=True)
    test.picture(first)
    test.picture(Picture(2, 1, -1, B))
    test.picture(Picture(3, 1, 6, P, True))
    test.submit(Picture(0, 2, 9, P), error=True)
    test.submit(Picture(4, 2, 6, B), error=True)
    test.submit(Picture(4, 1, 9, I, True), error=True)
    for poc in (-2, 3, 9):
        test.picture(Picture(4, 2, poc, B))
    test.submit(Picture(5, 0, 0, I, True, True))
    test.finish(FAILED)
    test.picture(Picture(6, 2, 3, B))
    test.picture(Picture(5, 0, 0, I, True, True))
    test.picture(Picture(6, 1, -3, B))
    test.picture(Picture(7, 14, -2147483648, I, True))
    test.picture(Picture(8, 15, 2147483647, I, True))
    test.picture(Picture(9, 0, -2, B))
    test.picture(Picture(10, 0, 11, P, True))
    test.picture(Picture(9, 1, 15, B))

    # Exhaust the P-list head decision for every distinct pair of four-bit
    # reference frame_num values and every current frame_num.
    for first_num, second_num in itertools.combinations(range(FRAME_NUM_MODULUS), 2):
        test.reset()
        test.picture(first)
        if first_num != 0:
            test.picture(Picture(1, first_num, 10, I, True))
        test.picture(Picture(2, second_num, 20, I, True))
        require(sorted(reference.frame_num for reference in test.dpb) == [first_num, second_num], "exhaustive warmup differs")
        for current_num in range(FRAME_NUM_MODULUS):
            test.picture(Picture(3, current_num, 30, P))
        for poc in (-32, 15, 46):
            test.picture(Picture(3, 0, poc, B))
    test.stats["exhaustive_p_head_comparisons"] = 120 * FRAME_NUM_MODULUS
    return test


def sony_pictures(trace, inventory):
    for key, expected in {"pic_order_cnt_type": 0, "log2_max_pic_order_cnt_lsb_minus4": 1,
                          "log2_max_frame_num_minus4": 0, "max_num_ref_frames": 2,
                          "gaps_in_frame_num_(?:value_)?allowed_flag": 0, "frame_mbs_only_flag": 1,
                          "weighted_pred_flag": 0, "weighted_bipred_idc": 0,
                          "bottom_field_pic_order_in_frame_present_flag": 0}.items():
        require(set(field(trace, key)) == {expected}, f"unexpected SPS/PPS {key}")
    require(not field(trace, "memory_management_control_operation"), "adaptive reference marking occurs")
    packets = re.split(r"Packet: (\d+) bytes", trace)[1:]
    source = inventory["packets"]
    require(len(packets) == 870 and len(source) == 435, "wrong Sony access-unit count")
    result = []
    epoch_display = 0
    for index, frame in enumerate(source):
        size, packet = packets[index * 2:index * 2 + 2]
        timing = re.search(r"pts (-?\d+), dts (-?\d+), duration (\d+)", packet)
        require(timing and (int(size), *map(int, timing.groups())) ==
                (frame["avcc_bytes"], frame["pts"], frame["dts"], frame["duration"]), f"packet timing differs at {index}")
        nal = field(packet, "nal_unit_type")
        priority = field(packet, "nal_ref_idc")
        flags = {(kind == 5, ref != 0) for kind, ref in zip(nal, priority, strict=True) if kind in (1, 5)}
        require(sum(kind in (1, 5) for kind in nal) == 8 and len(flags) == 1, f"slice flags differ at {index}")
        (idr, reference), = flags
        if idr:
            epoch_display = frame["display_index"]
        poc = frame["display_index"] - epoch_display
        frame_nums = field(packet, "frame_num")
        classes = field(packet, "slice_type")
        require(idr == frame["idr"] and field(packet, "pic_order_cnt_lsb") == [poc % 32] * 8 and
                len(frame_nums) == len(classes) == 8 and len(set(frame_nums)) == len(set(classes)) == 1,
                f"POC or slice identity differs at {index}")
        kind = classes[0] % 5
        require(kind in (P, B, I), f"unsupported slice type at {index}")
        if kind in (P, B):
            require(field(packet, "num_ref_idx_l0_active_minus1") == [0] * 8 and
                    field(packet, "ref_pic_list_modification_flag_l0") == [0] * 8, f"unsupported L0 at {index}")
        if kind == B:
            require(field(packet, "num_ref_idx_l1_active_minus1") == [0] * 8 and
                    field(packet, "ref_pic_list_modification_flag_l1") == [0] * 8 and
                    field(packet, "direct_spatial_mv_pred_flag") == [1] * 8, f"unsupported L1 or B-direct mode at {index}")
        if idr:
            require(field(packet, "long_term_reference_flag") == [0] * 8 and
                    field(packet, "no_output_of_prior_pics_flag") == [0] * 8, f"unsupported IDR marking at {index}")
        elif reference:
            require(field(packet, "adaptive_ref_pic_marking_mode_flag") == [0] * 8, f"unsupported DPB marking at {index}")
        result.append(Picture(index, frame_nums[0], poc, kind, reference, idr))
    return result


def stock_sets(log, pictures):
    contexts = Counter(STOCK_NAL.findall(log))
    context, = (key for key, count in contexts.items() if count == len(pictures))
    prefix = f"[h264 @ {context}] "
    packets = []
    snapshots = None
    for line in log.splitlines():
        if not line.startswith(prefix):
            continue
        message = line[len(prefix):]
        if message.startswith("nal_unit_type: 9(AUD)"):
            snapshots = []
            packets.append(snapshots)
        elif snapshots is not None and message == "short term list:":
            snapshots.append([])
        elif snapshots and (reference := STOCK_REF.fullmatch(message)):
            snapshots[-1].append(tuple(map(int, reference.groups())))
    require(len(packets) == len(pictures) and all(rows for rows in packets), "stock decode did not expose every DPB snapshot")
    current_bias = 0
    normalized = []
    for picture, snapshots in zip(pictures, packets, strict=True):
        entries = snapshots[-1]
        if picture.idr:
            (frame_num, current_bias), = entries
            require(frame_num == 0, "stock IDR frame_num differs")
        normalized.append(sorted((frame_num, poc - current_bias) for frame_num, poc in entries))
    return normalized


def capture_stderr(command, path):
    with path.open("wb") as output:
        subprocess.run(command, stdout=subprocess.DEVNULL, stderr=output, check=True, timeout=180)
    return path.read_text()


def camera_vectors(clip, manifest, ffmpeg, work):
    inventory = json.loads(manifest.read_text())
    require(digest(clip) == inventory["source_sha256"] == SONY_SHA256, "wrong Sony camera clip or manifest")
    headers = capture_stderr([ffmpeg, "-nostdin", "-v", "info", "-nostats", "-copyts", "-i", clip, "-map", "0:v:0",
                              "-c:v", "copy", "-bsf:v", "trace_headers", "-f", "null", "-"], work / "headers.log")
    pictures = sony_pictures(headers, inventory)
    stock = capture_stderr([ffmpeg, "-nostdin", "-v", "repeat+debug", "-nostats", "-xerror", "-threads", "1", "-debug", "mmco",
                            "-i", clip, "-map", "0:v:0", "-f", "null", "-"], work / "stock-dpb.log")
    snapshots = stock_sets(stock, pictures)
    test = Vectors()
    for picture, snapshot in zip(pictures, snapshots, strict=True):
        test.picture(picture)
        require(sorted((entry.frame_num, entry.poc) for entry in test.dpb) == snapshot,
                f"stock DPB differs after access unit {picture.surface}")
    metadata = [(picture.frame_num, picture.poc, picture.slice_type, picture.reference, picture.idr) for picture in pictures]
    receipt = {"source_sha256": SONY_SHA256, "access_units": len(pictures), "slice_headers": 8 * len(pictures),
               "types": dict(sorted(Counter("PBI"[picture.slice_type] for picture in pictures).items())),
               "frame_num_bits": 4, "poc_lsb_bits": 5, "metadata_sha256": sha256(json.dumps(metadata).encode()).hexdigest(),
               "stock_dpb_snapshots": len(snapshots), "stock_dpb_snapshots_sha256": sha256(json.dumps(snapshots).encode()).hexdigest()}
    return test, receipt


def simulate(binary, test, stem, work):
    vectors = work / f"{stem}.txt"
    vectors.write_text("\n".join(test.rows) + "\n")
    for stalls in (0, 1):
        transcript = subprocess.check_output([binary, vectors, str(stalls)], text=True, timeout=30)
        expected = (f"AVC_REFERENCE_PASS plans={test.stats['plans']} completion_events={test.stats['completion_events']} "
                    f"stalled={stalls}\n")
        require(transcript == expected, f"unrecognized simulation transcript for {stem}")
    return dict(sorted(test.stats.items())), digest(vectors)


def run(work, verilator, clip=None, manifest=None, ffmpeg=None):
    work.mkdir(parents=True)
    hawkeye = HERE.parents[2]
    tools = runpy.run_path(str(hawkeye / "tests/hevc-native-replay/replay.py"))
    environment = tools["verilator_environment"](verilator)
    obj = work / "obj"
    with (work / "build.log").open("wb") as output:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--Wall", "-j", "2", "--Mdir", obj,
                        "--top-module", RTL.stem, RTL, TESTBENCH], env=environment,
                       stdout=output, stderr=subprocess.STDOUT, check=True, timeout=180)
    binary = obj / f"V{RTL.stem}"
    comparisons, vectors_sha = simulate(binary, directed_vectors(), "directed", work)
    result = {"scope": "H.264 short-term reference and fenced surface ownership RTL simulation",
              "rtl_sha256": digest(RTL), "testbench_sha256": digest(TESTBENCH), "physical_hardware": False,
              "directed": {"vectors_sha256": vectors_sha, **comparisons}}
    if clip is not None:
        test, receipt = camera_vectors(clip, manifest, ffmpeg, work)
        comparisons, vectors_sha = simulate(binary, test, "sony", work)
        result["sony"] = {**receipt, "vectors_sha256": vectors_sha, **comparisons}
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--clip", type=Path)
    parser.add_argument("--packet-manifest", type=Path)
    args = parser.parse_args()
    if (args.clip is None) != (args.packet_manifest is None):
        parser.error("the Sony comparison requires both --clip and --packet-manifest")
    tool = Path(shutil.which(args.verilator) or args.verilator).absolute()
    result = run(args.work.resolve(), tool, args.clip, args.packet_manifest, args.ffmpeg)
    report = args.work / "comparison.json"
    report.write_text(json.dumps(result, indent=2) + "\n")
    expected = json.loads(EXPECTED.read_text())
    if args.clip is None:
        expected.pop("sony")
    require(result == expected, "verification differs from the checked receipt")
    print(report)
