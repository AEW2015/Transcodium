#!/usr/bin/env python3
"""Analyze recorded primary H480 and K1080 trials. No device or simulator access.

Run from fpv800 with notebook Python, -B E/bench/regions/analyze.py K H
Optional --first 1 limits each selected architecture to scene 01.
Results are JSON on stdout. Only a complete successful run returns status PASS.
"""
import argparse
import csv
from hashlib import sha256
from importlib import import_module
import json
from pathlib import Path
import subprocess
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from review.last import FF, Repack, filehash, require

# Size, profile code, number of 30-picture trials per video in the primary run.
CONFIG = {"K": (1920,1080,4,5), "H": (854,480,1,2)}
BASE, STRIDE, WORD, RECORD = 0x01000000, 0x00400000, 32, 272
MASK = (1 << 32) - 1
BITS = np.array([n.bit_count() for n in range(256)], dtype=np.uint8)


class Histories:
    """Exact equivalence classes of AXI word histories, no hash comparison.

    A pair is distinguishable once the payloads differed in any one picture.
    Group only outstanding equal histories by their old label and all 32 new
    bytes. Freeze singletons outside the range used for active class labels.
    """
    def __init__(self, n):
        self.labels = np.zeros(n, dtype=np.uint32)
        self.open = np.arange(n, dtype=np.uint32)
        self.pictures = 0

    def add(self, data):
        require(data.nbytes == len(self.labels)*WORD, "history size mismatch")
        self.pictures += 1
        idx = self.open
        if not idx.size:
            return
        row = np.empty((idx.size, WORD+4), dtype=np.uint8)
        row[:, :4] = self.labels[idx].view(np.uint8).reshape(-1,4)
        row[:, 4:] = data.reshape(-1,WORD)[idx]
        _, inverse, counts = np.unique(row.view("V36").ravel(), return_inverse=True, return_counts=True)
        single = counts[inverse] == 1
        self.labels[idx] = np.where(single, idx + len(self.labels), inverse)
        self.open = idx[~single]

    def report(self):
        require(self.pictures > 0, "no histories")
        n = len(self.labels)
        _, counts = np.unique(self.labels, return_counts=True)
        all_pairs = n*(n-1)//2
        same = int(np.sum(counts*(counts-1)//2))
        lines = {}
        for bit in range((n-1).bit_length()):
            mask = 1 << bit
            low = np.arange(n-mask, dtype=np.uint32)
            low = low[(low & mask) == 0]
            contrast = int(np.count_nonzero(self.labels[low] != self.labels[low+mask]))
            lines[f"A{bit+5}"] = dict(pairs=len(low), distinguished=contrast, equal=len(low)-contrast)
        return dict(pictures=self.pictures, words=n, unique_histories=len(counts),
                    distinct_from_every_other_word=int(np.count_nonzero(counts == 1)),
                    all_word_pairs=all_pairs, distinguished_pairs=all_pairs-same,
                    equal_pairs=same, single_bit_pairs=lines)


def distribution(counts):
    sample = counts.size
    total = int(counts.sum())
    static = int(np.count_nonzero(counts == 0))
    return dict(positions=sample, changed=sample-static, static=static,
                min_changes=int(counts.min()), max_changes=int(counts.max()),
                mean_changes=total/sample, changes=total)


def byte_fields(counts):
    d = counts.reshape(-1, RECORD)
    return dict(all_bytes=distribution(d), y_uv=distribution(d[:,:258]),
                y=distribution(d[:,:256]), uv=distribution(d[:,256:258]),
                zero_fill=distribution(d[:,258:]))


class Slot:
    def __init__(self, slot, size):
        self.base = BASE + slot*STRIDE
        self.slot = slot
        self.size = size
        self.changes = np.zeros(size, dtype=np.uint16)
        self.varied = np.zeros(size, dtype=np.uint8)
        self.first = self.last = None
        self.comparisons = self.writes = self.reads = 0
        self.wbeats = self.vbeats = self.rbeats = self.replies = 0
        self.words = Histories(size//WORD)
        self.reused = Histories(size//WORD)
        self.previous_scene = None

    def write(self, scene, payload, row):
        if self.first is None:
            self.first = payload.copy()
        self.varied |= self.first ^ payload
        if self.previous_scene == scene:
            self.changes += self.last != payload
            self.comparisons += 1
        self.previous_scene = scene
        self.last = payload.copy()
        self.words.add(payload)
        self.writes += 1
        self.wbeats += int(row["write_beats"])
        self.vbeats += int(row["verify_beats"])
        self.replies += int(row["write_replies"])

    def read(self, scene, beats):
        require(self.last is not None and self.previous_scene == scene, "prior slot not populated")
        self.reads += 1
        self.rbeats += beats
        # Only include pictures with a later prediction read in the SAME trial.
        self.reused.add(self.last)

    def report(self):
        counts = byte_fields(self.changes)
        changed_bits = BITS[self.varied]
        require(not self.varied.reshape(-1, RECORD)[:,258:].any(), "changed record filler")
        require(self.wbeats == self.vbeats == self.writes*self.size//WORD, "bad write totals")
        require(self.rbeats == self.reads*self.size//WORD, "bad prior read totals")
        return dict(slot=self.slot, base_hex=hex(self.base), end_exclusive_hex=hex(self.base+self.size),
                    bytes_per_picture=self.size, slot_capacity=STRIDE,
                    bytes_outside_footprint=STRIDE-self.size,
                    traffic=dict(written_pictures=self.writes, prior_read_pictures=self.reads,
                                 write_beats=self.wbeats, verification_beats=self.vbeats,
                                 write_bytes=WORD*self.wbeats, verification_bytes=WORD*self.vbeats,
                                 prior_read_beats=self.rbeats, prior_read_bytes=WORD*self.rbeats,
                                 successful_write_bursts=self.replies),
                    within_scene_same_slot=dict(comparisons_per_position=self.comparisons, **counts),
                    over_all_selected_writes=dict(
                        varied_bytes=int(np.count_nonzero(self.varied)),
                        static_bytes=int(np.count_nonzero(self.varied == 0)),
                        static_y_uv_bytes=int(np.count_nonzero(self.varied.reshape(-1,RECORD)[:,:258] == 0)),
                        varied_bit_positions=int(changed_bits.sum()),
                        static_bit_positions=int(self.size*8-changed_bits.sum()),
                        bytes_with_all_eight_bits_varied=int(np.count_nonzero(changed_bits==8))),
                    verified_writes=self.words.report(),
                    writes_followed_by_prediction_read=self.reused.report())


class Exercise:
    def __init__(self, size):
        require(0 < size <= STRIDE and size % RECORD == size % WORD == 0, "invalid footprint")
        self.slots = [Slot(i, size) for i in (0,1)]
        self.offset = np.zeros(size, dtype=np.uint16)
        self.words = np.zeros(size//WORD, dtype=np.uint16)
        self.records = np.zeros(size//RECORD, dtype=np.uint16)
        self.generation = None
        self.comparisons = 0

    def accept(self, scene, frame, data, row):
        g = int(row["generation"])
        slot = self.slots[g & 1]
        old = self.slots[1 - (g & 1)]
        require(data.dtype == np.uint8 and data.nbytes == slot.size, "incorrect record payload")
        require(not data.reshape(-1,RECORD)[:,258:].any(), "nonzero reserved LAST bytes")
        require(0 <= g <= MASK and int(row["key"]) == int(frame == 0), "invalid generation or key")
        if frame:
            require(self.generation is not None and g == (self.generation+1) & MASK, "nonconsecutive commit")
        payload = data.reshape(-1)
        n = slot.size//WORD
        reads = int(row["prior_beats"])
        require(reads == (n if frame else 0) and int(row["write_beats"]) == int(row["verify_beats"]) == n
                and int(row["write_replies"]) == (n+63)//64, "unexpected AXI counts")
        if frame:
            old.read(scene, reads)
            different = old.last != payload
            self.offset += different
            self.words += different.reshape(-1,WORD).any(axis=1)
            self.records += different.reshape(-1,RECORD).any(axis=1)
            self.comparisons += 1
        slot.write(scene, payload, row)
        self.generation = g

    def report(self):
        return dict(slots=[s.report() for s in self.slots],
                    opposite_slots_same_offset=dict(
                        comparisons_per_offset=self.comparisons,
                        byte_pairs=byte_fields(self.offset),
                        word_pairs=distribution(self.words),
                        record_pairs=distribution(self.records),
                        interpretation="Contrast between successive intended writes only. Cannot prove A22 isolation."))


def decode(directory, legacy, packer, rows, exercise):
    path = directory/"stream.obu"
    command = [str(FF), "-nostdin", "-v", "error", "-xerror", "-threads", "1",
               "-filter_threads", "1", "-c:v", "libdav1d", "-f", "obu", "-i", str(path),
               "-fps_mode", "passthrough", "-pix_fmt", "yuv420p", "-threads", "1",
               "-f", "rawvideo", "-"]
    raw, records = sha256(), sha256()
    checks = [r["last_check128"] for r in rows]
    with subprocess.Popen(command, stdout=subprocess.PIPE) as child:
        try:
            for i, row in enumerate(rows):
                require(child.stdout.readinto(packer.raw) == len(packer.raw), f"short frame {i}")
                raw.update(packer.raw)
                records.update(bytes.fromhex(packer.digest()))
                require(legacy.check128(packer.records) == checks[i], f"LAST mismatch on frame {i}")
                exercise.accept(directory.name, i, packer.records, row)
            require(not child.stdout.read(1), "extra AV1 pictures")
            require(child.wait(timeout=10) == 0, "dav1d decode failed")
        except BaseException:
            if child.poll() is None:
                child.kill()
            raise
    other = legacy.decode(path, packer.cols*64, packer.rows*64, checks, "libaom-av1", FF)
    require((raw.hexdigest(), records.hexdigest()) == other, "decoder or repacked-record mismatch")
    return dict(decoded_sha256=other[0], frame_record_hashes_sha256=other[1])


def analyze(arch, count):
    width, height, profile, passes = CONFIG[arch]
    root = ROOT/"evidence"/f"board{arch}"/f"{arch}-{height}p30"
    legacy = import_module(f"{arch}.verify.check_last")
    require(legacy.FAST is not None, "missing archived LAST helper")
    packer = Repack(width,height)
    exercise = Exercise(packer.records.nbytes)
    receipts = []
    image = None
    for num in range(1, count+1):
        scene = f"{num:02}"
        d = root/scene
        try:
            source = d/"encode.json"
            meta = json.loads(source.read_text())
            require((meta["arch"],meta["scene"],meta["width"],meta["height"],meta["fps"]) ==
                    (arch,scene,width,height,30), "unexpected profile")
            require(meta["live"] is False and meta["timeline"] == 30 and meta["start"] == 0 and
                    meta["source_frames"] == list(range(30)) and meta["keys"] == [0] and
                    meta["gain_code"] == 0, "unexpected primary run")
            if image is None:
                image = meta["image"]
                require(image == filehash(ROOT/arch/"build/route63/routed.bit"), "route63 image mismatch")
            require(meta["image"] == image, "mixed image revisions")
            for name, field in (("stream.csv","trace_sha256"),("stream.obu","obu_sha256")):
                require(filehash(d/name) == meta[field], f"{name} digest mismatch")
            with (d/"stream.csv").open(newline="") as stream:
                rows = list(csv.DictReader(stream))
            require(len(rows)==30, "expected thirty rows")
            if receipts:
                expected = (receipts[-1]["first_generation"] + passes*30) & MASK
                require(int(rows[0]["generation"]) == expected, "unexpected inter-scene generation stride")
            with (d/"stream.obu").open("rb") as stream:
                for i,row in enumerate(rows):
                    key = (i == 0)
                    fid = ((profile | (int(key)<<5))<<56) | (num<<24) | i
                    require(int(row["frame_id"]) == fid and int(row["frame"]) == i and
                            int(row["q"]) == 160 and int(row["requests"]) == 1 and
                            int(row["read_bytes"]) == int(row["write_bytes"]) == 0, f"frame {i} metadata")
                    require(int(row["snapshot_ns"])>0 and 0 <= int(row["max_first_latency"]) < 32768,
                            f"invalid snapshot for {i}")
                    n = int(row["bytes"])
                    require(3 < n <= 8300, f"frame {i} length")
                    packet = stream.read(n)
                    require(len(packet) == n and packet[:3] == (b"\x12\0\x0a" if key else b"\x12\0\x32"),
                            f"frame {i} packet mismatch")
                require(not stream.read(1), "trailing packet data")
            proof = decode(d,legacy,packer,rows,exercise)
            receipts.append(dict(scene=scene, name=meta["name"], first_generation=int(rows[0]["generation"]),
                                 last_generation=exercise.generation, encode_sha256=filehash(source),
                                 trace_sha256=meta["trace_sha256"], obu_sha256=meta["obu_sha256"], **proof))
        except Exception as exc:
            raise ValueError(f"{d}: {exc}") from exc
    return dict(height=height, width=width, coded_width=packer.cols*64, coded_height=packer.rows*64,
                image_sha256=image, verifier_sha256=filehash(Path(legacy.__file__)),
                lib_sha256=filehash(legacy.LIB), scenes=count, pictures=count*30,
                receipts=receipts, **exercise.report())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("architectures", nargs="+", choices=CONFIG)
    parser.add_argument("--first", type=int, choices=range(1,17), default=16)
    args = parser.parse_args()
    if len(set(args.architectures)) != len(args.architectures):
        parser.error("duplicate architecture")
    results = dict(script_sha256=filehash(Path(__file__)), ffmpeg_sha256=filehash(FF),
                   repack_sha256=filehash(ROOT/"review/last.py"), decoders=["libdav1d","libaom-av1"],
                   unit_bytes=dict(word=WORD, record=RECORD),
                   scope="Recorded commits and decoder-reconstructed payload diversity. No direct RAM dump or independent memory BIST.",
                   architectures={})
    try:
        for arch in args.architectures:
            results["architectures"][arch] = analyze(arch,args.first)
        results["status"] = "PASS" if args.first==16 else "PASS_SUBSET"
    except Exception as exc:
        results.update(status="FAIL_OR_INCOMPLETE", issue=str(exc))
    print(json.dumps(results,indent=2))
    return int("issue" in results)


if __name__ == "__main__":
    raise SystemExit(main())
