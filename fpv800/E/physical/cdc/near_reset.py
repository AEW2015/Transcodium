#!/usr/bin/env python3
"""Stage one APB reset change into a NEW directory, retaining all constraints.

    python3 -B E/physical/cdc/near_reset.py K/build/dma --dry-run
    python3 -B E/physical/cdc/near_reset.py K/build/dma K/build/near
    python3 -B E/physical/cdc/near_reset.py H/build/dma H/build/near

Use the new tree's own ip/, rtl/ and fpga/ for mapping. No routing, synthesis
or device access. Outputs have no timing approval. Require fresh physical and
timing audits including all of the added APB recovery and release endpoints.
"""
from hashlib import sha256
from pathlib import Path
import argparse
import json
import shutil
import sys

if __package__:
    from .check import APB_FILES, DMA, RESULT_FIFO, PCIE
    from .stage import require, digest, RTL
else:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from cdc.check import APB_FILES, DMA, RESULT_FIFO, PCIE
    from cdc.stage import require, digest, RTL


OLD = """    always_ff @(posedge apb_clk or negedge board_reset_n)
        if (!board_reset_n) apb_rst_pipe <= 0;
        else apb_rst_pipe <= {apb_rst_pipe[2:0],1'b1};
"""

NEW = """    // One pair receives the 250 MHz reset at the APB clock. The
    // downstream fanout now has a full APB cycle for reset recovery.
    // Assertion propagates asynchronously even when PCLK is stopped.
    // Release waits for two APB edges here and four in the original pipe.
    (* async_reg="true", syn_preserve=1 *) logic [1:0] apb_rst_head;
    always_ff @(posedge apb_clk or negedge board_reset_n)
        if (!board_reset_n) apb_rst_head <= 0;
        else apb_rst_head <= {apb_rst_head[0],1'b1};
    wire apb_local_reset_n = apb_rst_head[1];
    always_ff @(posedge apb_clk or negedge apb_local_reset_n)
        if (!apb_local_reset_n) apb_rst_pipe <= 0;
        else apb_rst_pipe <= {apb_rst_pipe[2:0],1'b1};
"""

# No generated-clock, timing-exception, PDC, PHY, DMA or IP edits.
EXPECTED = {**RTL, **APB_FILES, "pcie_ep.sv": PCIE, "dma_bench_wide.sv": DMA,
            "result_cdc.sv": RESULT_FIFO,
            "clocks.ldc": "2538230de959bf11b98997f3bb726a3588d97a01861510f5d76eca5ee4a33b01"}


def patch(source):
    require(digest(source) == APB_FILES["board_top.sv"], "expected the reviewed map5 board_top.sv")
    require(source.count(OLD.encode()) == 1, "missing original APB chain")
    result = source.replace(OLD.encode(), NEW.encode())
    require(result.count(NEW.encode()) == 1 and result.replace(NEW.encode(), OLD.encode()) == source,
            "unexpected changes outside reset logic")
    return result


def reset_model():
    """Exhaustively check the discrete shift recurrence, including stopped clocks.

    Model after asynchronous propagation, then sample pre-edge Q values on a
    clock edge. An edge coincident with release is either held or accepted.
    This logic check cannot establish analog propagation or routed slack.
    """
    start = (0, 0, 0)
    todo, states, transitions = {start}, set(), 0
    while todo:
        age, head, tail = todo.pop()
        states.add((age, head, tail))
        require(head == (1 << min(age, 2))-1, "head shift mismatch")
        require(tail == (1 << max(0, age-2))-1, "tail shift mismatch")
        require(bool(tail & 8) == (age == 6), "APB release must require six edges")
        for clear in (0, 1):
            for edge in (0, 1):
                age1 = 0 if clear else min(6, age+edge)
                head1 = 0 if clear else ((head << 1 | 1) & 3) if edge else head
                if clear or not head & 2:
                    tail1 = 0
                else:
                    tail1 = ((tail << 1 | 1) & 15) if edge else tail
                if clear:
                    require(head1 == tail1 == 0, "stopped clock did not assert reset")
                nxt = (age1, head1, tail1)
                if nxt not in states:
                    todo.add(nxt)
                transitions += 1
    require((6, 3, 15) in states and transitions == 28, "missing reset state")
    return {"states":len(states), "transitions":transitions, "release_edges":6,
            "extra_apb_edges":2, "extra_ns_at_62_5mhz":32}


def inventory(src):
    return {p.relative_to(src): sha256(p.read_bytes()).hexdigest()
            for p in src.rglob("*") if p.is_file()}


def stage(src, dest=None):
    src = Path(src).resolve(strict=True)
    require(src.is_dir() and all((src/k).is_dir() for k in ("rtl", "ip", "fpga")), "expected a dma tree")
    require(not any(p.is_symlink() for p in src.rglob("*")), "source symlink")
    before = inventory(src)
    for name, value in EXPECTED.items():
        folder = "ip" if name in ("pcie_ep.sv", "pll_250.sv") else "fpga" if name == "clocks.ldc" else "rtl"
        require(before.get(Path(folder)/name) == value, "unreviewed map5 input " + name)
    board = Path("rtl/board_top.sv")
    data = patch((src/board).read_bytes())
    result = dict(board_top_sha256=digest(data), original_sha256=before[board],
                  bridge_pdc_sha256=before[Path("rtl/bridge.pdc")], model=reset_model(),
                  dry_run=dest is None)
    if dest is None:
        return result
    dest = Path(dest).absolute()
    require(not dest.exists() and not dest.is_symlink() and src not in dest.resolve().parents,
            "choose a new private destination outside the source")
    shutil.copytree(src, dest)
    require((dest/board).stat().st_nlink == 1, "unexpected linked destination")
    (dest/board).write_bytes(data)
    require(inventory(src) == before, "source changed")
    require(inventory(dest) == {**before, board:digest(data)}, "copy differs outside board_top.sv")
    result.update(path=str(dest), ip_dir=str(dest/"ip"))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("src", type=Path)
    parser.add_argument("dest", type=Path, nargs="?")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if (args.dest is None) != args.dry_run:
        parser.error("specify either a new destination or --dry-run")
    print(json.dumps(stage(args.src, args.dest), indent=2))
