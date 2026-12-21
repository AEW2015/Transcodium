"""Validate process observations offline. No access to device nodes or PIDs."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Snapshot:
    state: str
    session: str
    opens: int
    accepted: int
    completed: int
    parked: bool = False
    master_disabled: bool = False
    owner_absent: bool = False


@dataclass(frozen=True)
class Process:
    pid: int
    exit_code: int
    result: str
    output_published: bool = False


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def check_overlap(mode, before, owner, contender, overlapping, stopped):
    """Verify the release evidence *before* allowing a separate successor."""
    expected = {
        "normal": (0, "ok"),
        "cancel": (130, "interrupted"),
        "abrupt": (-9, "signal"),
    }
    require(mode in expected, "unsupported exit mode")
    require(owner.pid != contender.pid and min(owner.pid, contender.pid) > 0,
            "distinct process identities required")
    require((owner.exit_code, owner.result) == expected[mode], "owner outcome requires operator review")
    require(owner.output_published is (mode == "normal"), "wrong owner output disposition")
    require((contender.exit_code, contender.result) == (3, "busy") and
            contender.output_published is False, "missing explicit Busy response")
    snapshots = (before, overlapping, stopped)
    require(before.session and all(s.session == before.session for s in snapshots),
            "session identity changed")
    require(before.state == "ready" and before.owner_absent and
            before.master_disabled and (before.opens == 0 or before.parked), "initial admission gate failed")
    require(overlapping.state == "busy" and not overlapping.owner_absent and not
            (overlapping.parked or overlapping.master_disabled), "missing ownership barrier")
    require(overlapping.opens == before.opens + 1 and stopped.opens == overlapping.opens,
            "unexpected number of successful opens")
    require(stopped.state == "ready" and stopped.parked and stopped.master_disabled and
            stopped.owner_absent, "unverified release")
    require(all(s.opens >= 0 and 0 <= s.completed <= s.accepted <= 108000 for s in snapshots) and
            before.completed == before.accepted and stopped.completed == stopped.accepted,
            "unreconciled session ledger")
    require(before.accepted < overlapping.accepted <= stopped.accepted and
            before.completed <= overlapping.completed <= stopped.completed, "ledger did not advance in order")
    require(overlapping.accepted > overlapping.completed, "did not exercise an in-flight frame")


def check_handoff(mode, before, owner, contender, overlapping, stopped, successor, final):
    check_overlap(mode, before, owner, contender, overlapping, stopped)
    require(successor.pid > 0 and successor.pid not in (owner.pid,contender.pid),
            "distinct process identities required")
    require((successor.exit_code, successor.result) == (0, "ok") and
            successor.output_published is True, "successor failed")
    require(final.session == before.session, "session identity changed")
    require(final.opens == stopped.opens + 1, "unexpected number of successful opens")
    require(final.state == "ready" and final.parked and final.master_disabled and final.owner_absent,
            "unverified release")
    require(stopped.accepted < final.accepted == final.completed <= 108000,
            "unreconciled session ledger")
