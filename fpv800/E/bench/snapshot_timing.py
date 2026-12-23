"""Apply after reader_host.py and before H/K paired_test.py. Safe to rerun.

The shared ready_ms endpoint is packet construction, before instrumentation.
snapshot_ns measures elapsed host time for the synchronous reader call alone,
including IPC, mapping, MMIO reads, validation and any scheduling delay. It
delays the next submission and the log write. Do not add it to ready_ms when
comparing packet construction or to observed inter-completion intervals,
which already include the preceding sample. Offline timing is a fixture only.

The stock LPC7_RESET ioctl pulses SESSION_RESET (BAR word 14), clearing the
codec. H/K map5 board_top instead derives ddr_reset_n from the physical reset,
PERST and endpoint application reset. Ingress wires this straight to the AXI
store, where only WAIT_COMMIT advances generation. The BAR snapshot FIFO is
reset by ddr_reset_n and rst_n, independently of SESSION_RESET. Keep the
32-bit count across trials but never across separate locked reader sessions.
The first sample establishes a baseline because the session need not begin
immediately after configuration. J/ddr/telemetry.py checks exact +1 modulo
2**32 thereafter, including key pictures, geometry changes and wraparound.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def replace_once(source, old, new):
    """Reject ambiguous inputs or partial edits before writing any scripts."""
    if source.count(new) == 1 and old not in source.replace(new, ""):
        return source
    if source.count(old) != 1 or new in source:
        raise ValueError(f"unexpected generated script near {old!r}")
    return source.replace(old, new)


def capture(source, arch):
    source = replace_once(source, "def execute(fd,t,digest,prep):",
                           "def execute(fd,t,digest,prep,previous_generation=None):")
    indent = "\n            " if arch == "H" else ""
    source = replace_once(source, f'''        if fd>=0:{indent}telemetry=ddr_reader.snapshot(fd,sub,frames[-1]["generation"] if j else None)
        else:telemetry={{}}''', '''        # Packet ready time above excludes synchronous diagnostics.
        snapshot_ns=0
        if fd>=0:
            previous=frames[-1]["generation"] if j else previous_generation
            snapshot_start=time.monotonic_ns()
            telemetry=ddr_reader.snapshot(fd,sub,previous)
            snapshot_ns=time.monotonic_ns()-snapshot_start
        else:telemetry={}''')
    source = replace_once(source, "last_check128=check,**telemetry))",
                           "last_check128=check,snapshot_ns=snapshot_ns,**telemetry))")
    source = replace_once(source, "            raise ValueError('decoder disagreement')",
                           """            raise ValueError('decoder disagreement')
    return frames[-1].get('generation')""")
    return replace_once(source, "                for trial in run:execute(fd,trial,a.digest,prep)",
                         """                # LPC7_RESET between trials leaves the AXI commit counter intact.
                previous_generation=None
                for trial in run:
                    previous_generation=execute(fd,trial,a.digest,prep,previous_generation)""")


def mock(source):
    source = replace_once(source, "receipts=[]", """receipts=[]
# Simulate a persistent AXI counter that wraps on trial two, picture zero.
previous_generation=None
next_generation=(1<<32)-len(SELECT)""")
    source = replace_once(source, """            assert previous==(len(checked) or None)
            checked.append(fid)
            return dict(generation=len(checked))""", """            global next_generation
            assert previous==(previous_generation if not checked else checked[-1])
            n=(8160,15232,18360,32640,69360)[(fid>>56)&7]
            words={0:0x3743504c,9:16,1:2,14:0,12:fid&0xffffffff,13:fid>>32,
                   32:next_generation,33:0 if fid>>61 else n,34:n,35:n,
                   36:(n+63)//64,37:40,38:2,39:3}
            sample=app.ddr_reader.t._sample
            if previous is not None and not checked:
                # Even a stale first keyframe with plausible counts must fail.
                try:sample({**words,32:previous}.__getitem__,fid,previous)
                except ValueError as exc:assert str(exc)=='skipped or stale generation'
                else:raise AssertionError('stale generation accepted')
            values=sample(words.__getitem__,fid,previous)
            checked.append(next_generation)
            next_generation=(next_generation+1)&0xffffffff
            return values""")
    source = replace_once(source, """            app.execute(9384,t,'simulation',None)
            assert len(checked)==len(SELECT)""", """            previous_generation=app.execute(9384,t,'simulation',None,previous_generation)
            assert previous_generation==checked[-1] and len(checked)==len(SELECT)
            with (t.target/'stream.csv').open() as trace:
                rows=list(app.csv.DictReader(trace))
            assert [int(x['generation']) for x in rows]==checked
            assert all(int(x['snapshot_ns'])>0 for x in rows)
            assert all(float(x['ready_ms'])==(int(x['done_ns'])-int(x['start_ns']))/1e6 for x in rows)""")
    return replace_once(source, "with all DMA bytes checked',replays=receipts,",
                        """with all DMA bytes checked and synthetic BAR snapshots',
          generation_checks='continuous across trial reset, stale rejected, rollover accepted',
          snapshot_ns='mock only',replays=receipts,""")


def main():
    updates = {}
    for arch in ("H", "K"):
        base = ROOT / arch / "build"
        for name, patch in (("paired_capture.py", lambda s: capture(s, arch)),
                            ("paired_test.py", mock)):
            path = base / name
            original = path.read_text()
            revised = patch(original)
            compile(revised, str(path), "exec")
            if patch(revised) != revised:
                raise ValueError(f"patch is not idempotent for {path}")
            if original != revised:
                updates[path] = revised
    for path, revised in updates.items():
        path.write_text(revised)
        print("Updated", path.relative_to(ROOT))
    if not updates:
        print("H/K snapshot timing and generation checks already installed")


if __name__ == "__main__":
    main()
