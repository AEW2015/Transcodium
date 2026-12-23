#!/usr/bin/env python3
"""Build a private LPDDR4 PCIe TX-only proposal. No route or device operations."""
import argparse
import difflib
from hashlib import sha256
from pathlib import Path

HERE=Path(__file__).resolve().parent
BASE='b9c62d48b368b6d7925672b15eaf45cb08da858b7443825b6feb5e6a3959773c'


def patch(source):
    if sha256(source.encode()).hexdigest()!=BASE:
        raise ValueError('Expected exact APB H/K map5 bridge_top.sv')
    edits=[
        ('#(.WIDTH(146), .NATIVE_READY(1)) wide_transmit',
         '#(.WIDTH(146), .NATIVE_READY(1), .TX_QUEUE(1)) wide_transmit'),
        ('    parameter integer NATIVE_READY = 0\n',
         '    parameter integer NATIVE_READY = 0,\n    parameter integer TX_QUEUE = 0\n'),
        ('''        always @(posedge clk) begin
            occupied <= rst_n && (in_valid || full || (occupied && !out_ready));
            full <= rst_n && !out_ready && (full || (occupied && in_valid));
        end''',
         '''        if (TX_QUEUE) begin : tx_flags
            // Keep late PCIELL VC_TX_READY0 in the final LUT only.
            // A second beat already buffered also refills the head.
            (* syn_keep=1 *) wire refill;
            assign refill = in_valid || full;
            always @(posedge clk) begin
                if (!rst_n) occupied <= 1'b0;
                else occupied <= refill || (occupied && !out_ready);
            end
        end else begin : rx_flags
            always @(posedge clk)
                occupied <= rst_n && (in_valid || full || (occupied && !out_ready));
        end
        always @(posedge clk)
            full <= rst_n && !out_ready && (full || (occupied && in_valid));''')]
    for old,new in edits:
        if source.count(old)!=1:raise ValueError(old)
        source=source.replace(old,new)
    return source


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('source',nargs='?',type=Path,default=HERE.parents[2]/'K/build/map5/inputs/bridge_top.sv')
    args=ap.parse_args()
    source=args.source.read_text()
    updated=patch(source)
    out=HERE/'build'
    out.mkdir(exist_ok=True)
    candidate=out/'bridge_top.sv'
    candidate.write_text(updated)
    (out/'reference.sv').write_text(source[source.index('module tlp_beat_queue'):].replace('module tlp_beat_queue','module reference_queue'))
    (out/'candidate.sv').write_text(updated[updated.index('module tlp_beat_queue'):])
    (HERE/'bridge.patch').write_text(''.join(difflib.unified_diff(
        source.splitlines(True),updated.splitlines(True),'a/bridge_top.sv','b/bridge_top.sv')))
    print(sha256(updated.encode()).hexdigest(),candidate)


if __name__=='__main__':main()
