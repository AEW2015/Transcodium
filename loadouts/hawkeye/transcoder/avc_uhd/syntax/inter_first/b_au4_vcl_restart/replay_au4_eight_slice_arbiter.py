#!/usr/bin/env python3
"""Replay all eight original Sony AU4 decoder lanes against the synthesizable arbiter."""

import json

from replay_au4_eight_slice import (
    LABELS, MAIN_RESULT, SERIAL_RESULT, compare_reference_order, compile_decoder, inputs, parser, receipt, replay,
)
from replay_au4_packed_reference import HERE, change, digest, require
from replay_au4_shared_ddr_arbiter import ARBITER as FOUR, BRIDGE, compile_arbiter
from stage_au4_eight_slice import bus as host_bus, driver as host_driver, write_bus
from stage_au4_reference_arbiter8 import ARBITER, source


RESULT = "sony-b-au4-eight-slice-rtl-reference-arbiter.json"


def driver(text):
    return change(host_driver(text), '#include "Vsony_b_intra_tb.h"\n',
                  f'#include "Vsony_b_intra_tb.h"\n#include "V{ARBITER}.h"\n')


def entry(text):
    text = change(text, "check(argc == 10,", "check(argc == 10 || argc == 11,")
    return change(text, "    fabric.set_references(refs);",
                  """    if (argc == 11) fabric.set_write_slot_period(std::stoul(argv[10]));
    fabric.set_references(refs);""")


def bus(text):
    text = host_bus(text)
    begin = text.index("    bool commit_memory() {")
    end = text.index("\npublic:", begin)
    text = text[:begin] + f'#include "{BRIDGE}"\n' + text[end:]
    text = change(text, "{ references = &surfaces; }", "{ references = &surfaces; initialize_arbiter(); }")
    text = change(text, "    bool uses_shared() const { return shared; }", """    void set_write_slot_period(unsigned period) {
        check(period >= 2, "write slot period must be at least two clocks");
        write_slot_period = period;
    }
    bool uses_shared() const { return shared; }""")
    return change(text, "            if (!live) break;", """            if (!live) {
                check(!commit_memory(), "RTL publication retained a live slice");
                ++cycle;
                break;
            }""")


def bridge(text):
    text = change(text, FOUR, ARBITER)
    text = change(text, "const std::vector<uint8_t>* reference_surface = nullptr;\n", "")
    text = change(text, 'rtl{"reference_arbiter"};', 'rtl{"reference_arbiter"};\nunsigned write_slot_period = 0;')
    text = change(text, "rtl.picture_slice_mask = 15;", "rtl.picture_slice_mask = 255;")
    text = change(text, "the initial four-slice picture", "the initial eight-slice picture")
    text = change(text, "reference_surface != nullptr", "references != nullptr")
    text = change(text, "const bool command_open = !ordered || cycle % 7 >= 2;",
                  """const bool modeled_write_slot = write_slot_period && cycle % write_slot_period == 0;
    const bool command_open = (!ordered || cycle % 7 >= 2) && !modeled_write_slot;""")
    text = change(text, "    rtl.client_read_handle = 0;",
                  "    for (unsigned word = 0; word < lane_count / 2; ++word) rtl.client_read_handle[word] = 0;")
    text = change(text, "rtl.client_read_handle |= uint64_t(lane.intent.offer.handle) << (16 * index);",
                  "rtl.client_read_handle[index / 2] |= uint32_t(lane.intent.offer.handle) << (16 * (index % 2));")
    text = change(text, """        const size_t base = fifo.front().offer.offset;
        check(base + 32 <= reference_surface->size(), "RTL arbiter command escaped the original AU0 reference");""",
                  """        const auto& offer = fifo.front().offer;
        const auto& pixels = reference(offer.handle);
        const size_t base = offer.offset;
        check(base + 32 <= pixels.size(), "RTL arbiter command escaped its original reference surface");""")
    text = change(text, "(*reference_surface)[base + 4 * word + byte]", "pixels[base + 4 * word + byte]")
    return change(text, "after all four slice terminals", "after all eight slice terminals")


def main():
    opts = parser()
    opts.add_argument("--schedules", nargs="+", choices=LABELS, default=LABELS)
    opts.add_argument("--write-slot-period", type=int, help="test one additional stressed run with periodic read-port blocking")
    args = opts.parse_args()
    if args.write_slot_period is not None and (args.write_slot_period < 2 or LABELS[1] not in args.schedules):
        opts.error("--write-slot-period requires a value of at least two and the ordered stall schedule")
    bfm_path = HERE / MAIN_RESULT
    bfm = json.loads(bfm_path.read_text())
    control, donor, sealed, stock, workers = inputs(args)
    require(bfm["prior_serial_receipt_sha256"] == digest(HERE / SERIAL_RESULT),
            "eight-host-lane baseline is not bound to the full serial native replay")
    args.output.mkdir(mode=0o700)
    rtl = args.output / f"{ARBITER}.sv"
    rtl.write_bytes(source())
    header = args.output / BRIDGE
    header.write_text(bridge((HERE / BRIDGE).read_text()))
    obj, library = compile_arbiter(args, name=ARBITER, source=rtl)
    model, compiled = compile_decoder(args, control, donor, sealed, workers,
                                      bus_file=write_bus(args.output, bus), driver_transform=driver, extra=(header,),
                                      entry_transform=entry,
                                      options=("-CFLAGS", f"-I{obj}", "-LDFLAGS", str(library)))
    result = receipt(compiled)
    result.update(scope="Eight live original AU4 decoder instances with synthesizable shared reference arbiter and modeled DDR",
                  reference_arbiter_rtl_sha256=digest(rtl), host_baseline_sha256=digest(bfm_path))
    for label in args.schedules:
        out_label = f"rtl-arbiter-{label}"
        exact = replay(args, model, label == LABELS[1], True, args.serial / label, sealed["results"][label],
                       stock, out_label, publication_delay=1)
        compare_reference_order(exact, bfm["results"][f"independent-{label}"])
        result["results"][out_label] = exact
        (args.output / RESULT).write_text(json.dumps(result, indent=2) + "\n")
        if args.write_slot_period and label == LABELS[1] and exact["budget_margin_cycles"] > 0:
            contention_label = f"{out_label}-write-slot-every-{args.write_slot_period}"
            contended = replay(args, model, True, True, args.serial / label, sealed["results"][label], stock,
                               contention_label, publication_delay=1, extra_args=(str(args.write_slot_period),))
            compare_reference_order(contended, bfm["results"][f"independent-{label}"])
            contended["modeled_write_slot_period"] = args.write_slot_period
            result["results"][contention_label] = contended
            (args.output / RESULT).write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
