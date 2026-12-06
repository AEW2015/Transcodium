#!/usr/bin/env python3
"""Run both Linux capture-CLI modes with a mock clock/BAR, without privileges."""

import csv
from itertools import product
from pathlib import Path
import struct
import subprocess
import tempfile


def main():
    source = Path(__file__).with_name("pio_pacing_mock.c").resolve()
    with tempfile.TemporaryDirectory() as temporary:
        work = Path(temporary)
        exe = work / "capture"
        subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", str(source),
                        "-o", str(exe)], check=True)
        bar = bytearray(4096)
        struct.pack_into("<I", bar, 0, 0x35435648)
        struct.pack_into("<I", bar, 0x1c, 0x01000201)
        (work / "bar").write_bytes(bar)
        payload = bytes(range(31))
        (work / "input").write_bytes(payload)
        (work / "lengths").write_text("1\n" * len(payload))
        for paced, profiled, idle_poll in product((False, True), repeat=3):
            output = work / f"output-{paced}-{profiled}-{idle_poll}"
            log = work / f"log-{paced}-{profiled}-{idle_poll}"
            options = [flag for flag, enabled in (("--pace-30", paced), ("--profile", profiled),
                                                  ("--idle-poll-us=100", idle_poll)) if enabled]
            subprocess.run([exe, *options, "bar", "input", "lengths", output, log],
                           cwd=work, check=True)
            assert output.read_bytes() == payload
            with log.open() as stream:
                rows = list(csv.DictReader(stream))
            assert len(rows) == len(payload)
            expected_fields = "sequence pts input_bytes output_bytes status submit_ns complete_ns".split()
            if paced:
                expected_fields.append("scheduled_ns")
            if profiled:
                expected_fields.extend("last_input_write_ns first_av1_byte_ns terminal_event_ns state_reads".split())
            assert list(rows[0]) == expected_fields
            epoch = int(rows[0]["submit_ns"])
            previous_end = epoch
            for i, raw in enumerate(rows):
                row = {key: int(value) for key, value in raw.items()}
                assert row["sequence"] == row["pts"] == i
                assert row["status"] == 0 and row["input_bytes"] == row["output_bytes"] == 1
                release = epoch + i * 1_000_000_000 // 30
                if paced:
                    assert row["scheduled_ns"] == release
                assert row["submit_ns"] == (max(release, previous_end) if paced else previous_end)
                assert row["complete_ns"] - row["submit_ns"] == (80_000_000 if i == 5 else 2_000_000)
                if profiled:
                    assert row["last_input_write_ns"] == row["submit_ns"] + 10
                    assert row["first_av1_byte_ns"] == row["complete_ns"] - 30
                    assert row["terminal_event_ns"] == row["complete_ns"] - 10
                    assert row["state_reads"] == 9
                previous_end = row["complete_ns"]
    print("PASS: 31 AUs in all eight modes, exact cadence, interrupted sleeps and profiling")


if __name__ == "__main__":
    main()
