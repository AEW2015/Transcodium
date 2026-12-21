"""Offline consistency check for the supervised 11-open V11d series.

Only reads captured files. A matching pair of series still needs an operator's
cold-power handoff record and release decision. Never reopens a device.
"""
import argparse
from hashlib import sha256
import json
import math
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import review_process
from review_clock import effective, same_snapshot
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from hawkeye.clips import SAMPLES, digest

CASES = ("first", "normal", "successor", "cancel", "successor", "abrupt", "successor")
JOBS = (("bunny01", "bunny", 900), ("minute01", "minute", 1800),
        ("load01", "load", 18000), ("load02", "load", 36000))
PASS = 18000
LIMIT = 108000


def check(test, detail):
    if not test:
        raise ValueError(detail)


def read(path):
    return json.loads(path.read_bytes())


def lines(path):
    with path.open("rb") as src:
        for line in src:
            yield json.loads(line)


def file_set(folder, hashes, needed):
    check(set(hashes) == set(needed), f"unexpected evidence set in {folder.name}")
    for name, expected in hashes.items():
        p = folder / name
        check(p.is_file() and not p.is_symlink() and digest(p) == expected, f"changed {p}")


def ledger(records, start, count, reference, discard, stream=None, *, encode_s=None):
    """Check the six-slot bound, exact sequence and repeat boundaries in one pass."""
    check(reference and count > 0 and (count % PASS == 0 if discard else count == len(reference)),
          "wrong workload length")
    check(discard == (stream is None), "missing or unexpected bitstream")
    posted = seen = ticks = peak = length = first_post = 0
    pending_ack = []
    passes = []
    fingerprint = sha256()
    for i, (seq, offer, ack, now, source, size, output, nbytes) in enumerate(records):
        check(all(type(n) is int for n in (seq, offer, ack, now, size, nbytes)) and
              i < count and seq == start + i and posted < offer < ack and seen < ack and
              ticks < now and 0 < size <= 0x200000 and 0 < nbytes <= 0x80000 - 32,
              f"invalid admission or completion at {i}")
        if i == 0:
            first_post = offer
        pending_ack = [a for a in pending_ack if a >= offer]
        pending_ack.append(ack)
        peak = max(peak, len(pending_ack))
        check(peak <= 6, f"seventh outstanding frame at {i}")
        cycle = (i % PASS) % len(reference) if discard else i
        check((source, output) == reference[cycle], f"hash mismatch at {i}")
        if not discard:
            raw = stream.read(nbytes)
            check(len(raw) == nbytes and sha256(raw).hexdigest() == output, f"bad HEVC frame {i}")
        fingerprint.update(f"{source} {size} {output} {nbytes}\n".encode("ascii"))
        length = i + 1
        if discard and length % PASS == 0:
            passes.append(fingerprint.hexdigest())
            fingerprint = sha256()
        posted, seen, ticks = offer, ack, now
    check(length == count, "short ledger")
    # Host observations use monotonic_ns(). The SDK wraps them in a monotonic()
    # interval. Do not subtract driver ticks, which have a separate origin.
    if encode_s is not None:
        check(0 < seen - first_post <= math.ceil(encode_s * 1e9) + 1000, "ledger outside encode time")
    if not discard:
        check(not stream.read(1), "trailing HEVC data")
    return peak, passes


def parked(rows, identity, opens, done):
    host, card, pci, driver = rows
    boot, inode, _, build, image, sof, boot_ms = identity
    check(host["live"] == host["cached"] == "8086:1905" and host["bdf"] == "0000:00:01.1"
          and card["live"] == card["cached"] == "1172:a149" and card["bdf"] == "0000:02:00.0"
          and card["command"] == pci["command"] == 2 and pci["bar"] == pci["start"] == "0xdf200000"
          and pci["size"] == 4096 and pci["boot"] == boot and pci["driver"] == "hawkeye"
          and pci["link"]["current_link_width"] == pci["link"]["max_link_width"] == "1"
          and pci["link"]["current_link_speed"] == pci["link"]["max_link_speed"] == "8.0 GT/s PCIe",
          "PCI state")
    check(driver["build_id"] == build and driver["ino"] == inode and driver["refcnt"] == 0
          and driver["access"] is True, "driver state")
    items = driver["status"].split()
    s = dict(x.split("=", 1) for x in items)
    check(len(items) == len(s) and s["state"] == ("idle" if opens else "ready")
          and s["arm"] == ("41524d56" if opens else "41524d01")
          and int(s["drain"], 16) == (30 if opens else 1) and s["abi"] == "1"
          and s["image"] == image and s["sof"] == sof and s["token"] == image[:16]
          and int(s["boot"], 16) == (boot_ms << 16 | 0x08fb)
          and all(int(s[k], 16) == 0 for k in ("head", "occupied", "flags"))
          and int(s["limit"]) == LIMIT and int(s["opens"]) == opens
          and int(s["completed"]) == int(s["accepted"]) == done, "stream state")
    return int(s["expires"])


def sample(folder, mode, count, refs, start, identity, index, expires):
    data = folder / "data"
    discard = mode == "load"
    hashes = read(data / "hashes.json")
    fields = {"before.json", "stopped.json", "frames.jsonl", "request.json", "result.json"}
    if not discard:
        fields.update(("output.hevc", "output.mp4"))
    file_set(data, hashes, fields)
    check({p.name for p in data.iterdir()} == fields | {"hashes.json"}, "unrecorded file")
    request = read(data / "request.json")
    check(request["mode"] == mode and request["sdk"] == identity[2]
          and request["frames"] == count and request["first"] == start
          and request["repeat"] == (count // PASS if discard else 1), "request")
    for j, name in enumerate(("before", "stopped")):
        snap = read(data / (name + ".json"))
        state = snap["status"]
        check(snap["boot"] == identity[0] and int(snap["module_inode"]) == identity[1]
              and snap["refs"] == 0 and snap["command"] == 2 and state["state"] == "ready"
              and state["opens"] == index + j and effective(state["expires"], expires)
              and state["completed"] == LIMIT - state["remaining"] == start + j * count
              and state["firmware"] == identity[4][:16] and state["boot_ms"] == identity[6],
              f"{name} SDK snapshot")
    result = read(data / "result.json")
    check(list(lines(folder / "runner.out"))[-1] ==
          {"evidence": digest(data / "hashes.json"), "result": result}, "runner result")
    check(result["first_sequence"] == start and result["next_sequence"] == start + count
          and result["frames"] == count and result["source_seconds"] == count / 30, "range")
    pre, run, post, total, cpu = (result[k] for k in ("preflight_seconds", "pcie_encode_seconds",
                                   "mux_verify_seconds", "total_seconds", "host_cpu_seconds"))
    check(all(math.isfinite(t) and t >= 0 for t in (pre, run, post, total, cpu))
          and run > 0 and math.isclose(pre + run + post, total)
          and math.isclose(count / run, result["encode_fps"]), "timing")
    records = lines(data / "frames.jsonl")
    order = ("camera", "bunny", "minute") if discard else (mode,)
    ref = [pair for k in order for pair in zip(refs[k]["input_hashes"], refs[k]["annex_b_hashes"])]
    if discard:
        check(result["output"] is result["mp4_sha256"] is None, "discard destination")
        peak, passes = ledger(records, start, count, ref, True, encode_s=run)
    else:
        check(hashes["output.mp4"] == result["mp4_sha256"] == refs[mode]["output_sha256"]
              and hashes["output.hevc"] == refs[mode]["annex_b_sha256"], "media digest")
        with (data / "output.hevc").open("rb") as stream:
            peak, passes = ledger(records, start, count, ref, False, stream, encode_s=run)
    return dict(mode=mode, frames=count, peak_outstanding=peak, passes=passes,
                mp4=result["mp4_sha256"], encode_s=run, total_s=total, host_cpu_s=cpu)


def handoff_review(review, cold, warm, cold_id, warm_id):
    check(review.get("schema") == 1 and review.get("user_confirmed_cold") is True
          and review.get("user_confirmed_warm") is True and
          review.get("source") == "operator review of user handoffs and captured PCI observations"
          and review.get("cold_boot") == cold_id and review.get("warm_boot") == warm_id
          and cold_id != warm_id and type(review.get("retrospective")) is bool, "operator boot binding")
    for record in (cold, warm):
        check(record.get("handed_back") is True and isinstance(record.get("answer"), str)
              and record["answer"].strip(), "missing operator handoff")
    check(cold.get("cold_cycle_complete") is True, "missing physical cold confirmation")
    if review["retrospective"]:
        # Early receipts predate recorded boot identifiers. Only admit the
        # original, separately reviewed digest and expose that limitation.
        check("boot" not in cold and "boot" not in warm and
              review["cold_source"] == "cold-handoff-confirmed.json", "historical schema")
    else:
        check(cold.get("boot") == cold_id and warm.get("boot") == warm_id
              and warm.get("warm_reboot_complete") is True, "handoff boot mismatch")


def series(root, refdir, pair_sha, kit_sha, final_sha, handoff_sha):
    refs = {}
    for name, (stem, expected) in SAMPLES.items():
        f = refdir / (stem + "-reference.json")
        check(digest(f) == expected, f"untrusted reference {name}")
        refs[name] = read(f)
    pair_path = root / "paired01/pair/pair.json"
    check(digest(pair_path) == pair_sha, "module pairing")
    pair = read(pair_path)
    config = list(lines(root / "factory01/config.out"))
    cold = config[0]["boot"]
    check(len(config) == 10 and config[1:4] * 3 == config[1:] and
          config[2]["cached"] == config[2]["live"] == "165c:72b1" and config[2]["command"] == 0
          and config[3]["driver"] is None and config[3]["link"]["current_link_width"] == "8",
          "factory record")
    programs = list(root.glob("program-d7-*/programmed.json"))
    check(len(programs) == 1, "expected one successful programming record")
    program = programs[0].parent
    proof = read(programs[0])
    check((program / "stp.exit").read_text().strip() == "0" and
          digest(program / "v11d.program.log") == proof["programmer"] and
          digest(program / "stp.out") == proof["transcript"] and
          proof["base"] == pair["base_id"] and proof["sof"] == pair["sof_sha256"] and
          list(lines(program / "config.out")) == config, "SRAM load")
    review_path = root / "handoff-review.json"
    check(digest(review_path) == handoff_sha, "handoff digest")
    review = read(review_path)
    if review["retrospective"]:
        check(handoff_sha == "265ba07c71ec535ba385fd129dd7e9ba7b0307474327115866923b531ee73954",
              "unknown historical handoff")
    source = "cold-handoff-confirmed.json" if review["retrospective"] else "cold-confirmed.json"
    check(review["cold_source"] == source and review["warm_source"] == "manual-warm01.json",
          "handoff sources")
    file_set(root, review["evidence"], (source, "manual-warm01.json", "factory01/config.out",
                                        "warm-host02/host.out"))
    hand = read(root / source)
    cases = [root / f"camera-case{i:02d}-{name}" for i, name in enumerate(CASES)]
    identity = read(cases[0] / "data/before.json")["identity"]
    warm = read(root / "manual-warm01.json")
    handoff_review(review, hand, warm, cold, identity[0])
    check(next(lines(root / "warm-host02/host.out"))["boot"] == identity[0], "warm host binding")
    check(hand["received_utc"] <= read(root / "factory01/config.start")["time"]
          < read(program / "entry.json")["time"] < proof["time"] < warm["utc"]
          <= read(root / "warm-host02/host.start")["time"] < read(root / "grant01/initial.start")["time"],
          "out-of-order handoff")
    prev = list(lines(root / "grant01/final.out"))
    installed = read(root / "grant01/installed.out")
    expires = installed["expires"]
    check(installed["boot"] == identity[0] and installed["event"] == "installed" and
          effective(parked(prev, identity, 0, 0), expires), "grant or deadline")
    last = read(cases[-1] / "decision.json")
    camera = review_process.audit([c / "data" for c in cases], last["receipt"], kit_sha,
                                  pair, identity[0], expires, refs["camera"])
    check(camera["completed"] == 677 and not camera["stderr_review_required"]
          and tuple(entry["mode"] for entry in camera["cases"]) == CASES, "camera sequence")
    samples = [root / ("job-" + stem) for stem, _, _ in JOBS]
    check(digest(samples[-1] / "final.out") == final_sha, "expected final snapshot")
    chain = sha256()
    done = 0
    media = []
    for i, folder in enumerate(cases + samples):
        proof_file = folder / "receipt.json"
        receipt = read(proof_file)
        check(receipt["pass_check"] is True and
              (root / (folder.name + "-run.exit")).read_text().strip() == "0", "runner exit")
        evidence = receipt["evidence"]
        for name in ("initial.out", "final.out", "runner.out", "runner.exit", "copy.exit",
                     "initial.exit", "final.exit"):
            check(digest(folder / name) == evidence[name] and
                  (not name.endswith(".exit") or (folder / name).read_text().strip() == "0"),
                  f"{folder.name} {name}")
        chain.update(sha256(proof_file.read_bytes()).digest())
        check(read(folder / "installed.out")["expires"] == expires and
              same_snapshot(list(lines(folder / "initial.out")), prev, expires),
              f"{folder.name} inter-job handoff")
        if i < len(CASES):
            check(camera["cases"][i]["receipt"] in (folder / "runner.out").read_text(),
                  f"case {i} receipt")
            done += 1 if CASES[i] in ("cancel", "abrupt") else 135
        else:
            _, mode, count = JOBS[i - len(CASES)]
            media.append(sample(folder, mode, count, refs, done, identity, i, expires))
            done += count
        final = list(lines(folder / "final.out"))
        check(final[:3] == prev[:3] and effective(parked(final, identity, i + 1, done), expires),
              f"state changed after open {i+1}")
        prev = final
    passes = [h for job in media for h in job["passes"]]
    check(len(passes) == 3 and len(set(passes)) == 1 and done == 57377, "discard repeat")
    return dict(factory_boot=cold, boot=identity[0], startup_ms=identity[6], pair=pair_sha, kit=kit_sha,
                program_record=digest(programs[0]), programmed_at=proof["time"], handoff=handoff_sha,
                retrospective_boot_binding=review["retrospective"], power_evidence="user confirmation",
                receipt_chain=chain.hexdigest(), final=final_sha, opens=11, completed=done,
                camera_mp4=refs["camera"]["output_sha256"], camera=camera, samples=media,
                discard_frames=len(passes)*PASS, pass_digest=passes[0], qualified=False)


def compare(first, second):
    check(len({s[k] for s in (first, second) for k in ("factory_boot", "boot")}) == 4,
          "boot IDs reused")
    check(first["programmed_at"] < second["programmed_at"] and
          all(first[k] != second[k] for k in ("program_record", "receipt_chain", "final")),
          "duplicate or out-of-order evidence")
    for k in ("kit", "pair", "camera_mp4", "pass_digest", "completed", "opens", "discard_frames"):
        check(first[k] == second[k], f"series mismatch in {k}")
    def outputs(s):
        return [(r["mode"], r["frames"], r["mp4"]) for r in s["samples"]]
    check(outputs(first) == outputs(second), "different media results")
    return dict(series=2, opens=first["opens"] + second["opens"],
                completed=first["completed"] + second["completed"],
                discard_frames=first["discard_frames"] + second["discard_frames"],
                distinct_os_boot_ids=True, power_evidence="user confirmation", operator_review_required=True,
                sustained_rate_qualified=False, qualified=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("first", type=Path)
    parser.add_argument("--second", type=Path)
    parser.add_argument("--references", type=Path, required=True)
    for name in ("pair", "kit", "first-final", "second-final", "first-handoff", "second-handoff"):
        parser.add_argument("--" + name + "-sha256", required=not name.startswith("second-"))
    args = parser.parse_args()
    check(bool(args.second) == bool(args.second_final_sha256) == bool(args.second_handoff_sha256),
          "second folder and both digests must go together")
    common = (args.references, args.pair_sha256, args.kit_sha256)
    first = series(args.first, *common, args.first_final_sha256, args.first_handoff_sha256)
    result = {"first": first}
    if args.second:
        second = series(args.second, *common, args.second_final_sha256, args.second_handoff_sha256)
        check(not second["retrospective_boot_binding"], "second series needs direct boot evidence")
        retirement = args.first / "retire-cold01/receipt.json"
        repeat = read(args.second / "cold-confirmed.json")
        verification = read(retirement.parent / "verification.json")
        check(verification["old_driver"][2]["command"] == 0 and
              verification["old_driver"][2]["boot"] == first["boot"] and
              verification["original_failure"] == digest(args.first / "retire01/receipt.json")
              and verification["receipt"] == digest(retirement.parent / "manual.jsonl")
              and verification["cold_confirmation"] == digest(args.second / "pending-cold.json"),
              "manual retirement record")
        check(read(retirement)["pass_check"] is True and digest(retirement) == repeat["retirement"]
              and read(retirement)["utc"] <= repeat["received_utc"], "first driver retirement")
        result.update(second=second, comparison=compare(first, second))
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
