"""Specialize a staged SCU200 single-column Q80 design for a small LUT budget."""
from pathlib import Path
import argparse
import subprocess
import sys
from shutil import copyfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent))
from prepare import replace


def splice(path, start, end, text):
    s = path.read_text()
    i = s.index(start)
    j = s.index(end, i)
    if s.count(start) != 1:
        raise ValueError(f"Ambiguous splice: {start}")
    path.write_text(s[:i]+text+s[j:])


def single_window(src):
    # One tile walks all 15 horizontal 128-pixel regions in order. The
    # 1024-pixel boundary needs no simultaneous second resident region.
    ddr = src / "av1_windowed_word_ddr.sv"
    replace(ddr, "    localparam int TILE_SPLIT = 1024;\n", "")
    replace(ddr, "result.bank = x >= 11'(TILE_SPLIT);", "result.bank = 1'b0;")
    # A two-entry unpacked array indexed by the constant bank number
    # lost the region tag during synthesis in Vivado 2026.2. Model the
    # single resident region explicitly, including the flush address.
    replace(ddr, "logic [1:0] resident, dirty;", "logic resident, dirty;")
    replace(ddr, "logic [8:0] window_region [2];",
            '(* DONT_TOUCH = "TRUE" *) logic [8:0] resident_region;')
    replace(ddr, "    logic flushing_bank;\n", "")
    replace(ddr, "    wire window_flush_bank = state == EVICT ? demand.bank : flushing_bank;\n", "")
    replace(ddr, ".flush_bank(window_flush_bank)", ".flush_bank(1'b0)")
    replace(ddr, "                        flushing_bank <= !dirty[0];\n", "")
    replace(ddr, "            resident <= 0;\n            dirty <= 0;\n            codec_epoch <= 0;",
            "            resident <= 0;\n            resident_region <= 0;\n            dirty <= 0;\n            codec_epoch <= 0;")
    text = ddr.read_text()
    for select in ("demand.bank","recon.bank","window_flush_bank","flushing_bank"):
        for name in ("resident", "dirty", "window_region"):
            text = text.replace(f"{name}[{select}]", "resident_region" if name=="window_region" else name)
    if "window_region" in text or "flushing_bank" in text or "dirty[" in text:
        raise ValueError("Multi-window logic left in the single-region controller")
    ddr.write_text(text)
    shell = src.parents[1]/"vivado/full_shell.tcl"
    replace(shell, "source $platform/verify_full_shell.tcl", """set region_ffs [get_cells -quiet -hierarchical -filter {NAME =~ *resident_region_reg* && REF_NAME =~ FD*}]
puts "SCU200_AV1_RESIDENT_REGION_FFS [llength $region_ffs] $region_ffs"
if {[llength $region_ffs] != 9} {error "Expected nine physical FFs for the AV1 resident region"}
source $platform/verify_full_shell.tcl""")
    store = src / "av1_window_store.sv"
    replace(store, "logic [1:0] bank_valid, bank_reference;", "logic bank_valid, bank_reference;")
    for name, select in (("bank_valid","fill_bank"), ("bank_valid","fill_done_bank"),
                         ("bank_reference","fill_done_bank"), ("bank_valid","read_bank"),
                         ("bank_reference","read_bank")):
        replace(store, f"{name}[{select}]", name)
    replace(store, "bank < 2; bank++", "bank < 1; bank++")
    for name, select in (("source_q","output_bank"), ("reference_q","output_bank"),
                         ("reconstruction_q","flush_done_bank")):
        replace(store, f"{name}[{select}]", f"{name}[0]")
    replace(store, "[1:0][255:0] source_q", "[0:0][255:0] source_q")
    replace(store, "[1:0][255:0] reconstruction_q", "[0:0][255:0] reconstruction_q")
    replace(store, "logic output_bank, output_has_reference;", "logic output_has_reference;")
    replace(store, "            output_bank <= read_bank;\n", "")


def mixed_windows(src):
    # Preserve separate source, LAST and recon regions on both sides of
    # x=1024. The second region uses LUTRAM to free 12 physical BRAMs.
    path = src/"av1_window_store.sv"
    rtl = path.read_text()
    start = "    for (genvar bank = 0; bank < 2; bank++) begin : windows"
    body = rtl[rtl.index(start)+len(start):rtl.index("endmodule",rtl.index(start))]
    if body.count('ram_style = "block"') != 3:
        raise ValueError("Unexpected window declarations")
    replace(path, start+body, start.replace("bank < 2", "bank < 1")+body+
            start.replace("bank = 0", "bank = 1").replace(": windows",": lut_windows")+
            body.replace('ram_style = "block"', 'ram_style = "distributed"'))


def worker(root, variant, dual, mixed):
    src = root / "rtl/common"
    top = root / "rtl/prores/prores_av1_fixed_axi.sv"
    pic = src / "av1_fixed_picture_encoder.sv"
    # Keep the validated external board and wrapper interfaces. The internal
    # one-tile picture controller uses direct, backpressured plane delivery.
    replace(top,".PARALLEL_TILES(PARALLEL_TILES)",".PARALLEL_TILES(1'b0)")
    replace(top,".OVERLAP_INTER_PLANES(OVERLAP_INTER_PLANES)",".OVERLAP_INTER_PLANES(1'b0)")
    if mixed:
        mixed_windows(src)
    elif not dual:
        single_window(src)
    module = HERE/"wide/worker.sv" if variant == "wide" else HERE/"worker.sv"
    copyfile(module,src/"av1_block_recon_ddr.sv")
    splice(pic, "    if (OVERLAP_INTER_PLANES &&", "    assign block_ready", """
    if (PARALLEL_TILES || OVERLAP_INTER_PLANES || TILE_SPLIT != WIDTH ||
        !PACKED_ROWS || Y_PITCH != 2048 || C_PITCH != 1024 || QINDEX != 80)
        initial $fatal(1,"Unexpected serial picture configuration");
    assign {overlap_start_valid, overlap_write_ready, overlap_level_ready, overlap_result_ready,
            overlap_chroma_plane, overlap_done, overlap_good, overlap_read_lane, overlap_write_lane,
            overlap_write_valid, overlap_level_lane, overlap_level_valid} = '0;
""")
    splice(pic,"    assign read_valid =", "    assign byte_valid", "")
    splice(pic,"    for (genvar p=0; p<3; p++) begin : edges", "    localparam int TILES", (HERE/"planes.sv").read_text())
    splice(pic,"                LOOKUP_EDGES:","                ROUND_DC:", """                LOOKUP_EDGES: state <= GET_EDGES;
                GET_EDGES: begin
                    dc_sum <= {1'b0,above_sum} + {1'b0,left_sum};
                    dc_shift <= (chroma ? 3'd3 : 3'd4) + 3'(above_available && left_available);
                    dc_has_neighbors <= above_available || left_available;
                    state <= ROUND_DC;
                end
""")


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("root",type=Path)
    p.add_argument("--parts",nargs="+",choices=("dct","entropy","transport","worker"),
                   default=["worker","dct","entropy","transport"])
    p.add_argument("--worker", choices=("serial","wide"), default="serial")
    windows = p.add_mutually_exclusive_group()
    windows.add_argument("--dual-window",action="store_true")
    windows.add_argument("--mixed-windows",action="store_true")
    p.add_argument("--period",type=int,choices=range(4,17))
    args=p.parse_args()
    if args.period is None:
        args.period = 5 if args.worker == "wide" else 8
    root=args.root.resolve(strict=True)
    if "worker" in args.parts:
        worker(root,args.worker,args.dual_window,args.mixed_windows)
    for part in ("dct","entropy","transport"):
        if part in args.parts:
            subprocess.run([sys.executable,"-B",HERE/part/"apply.py",root],check=True)
    if args.dual_window or args.mixed_windows:
        common = root/"rtl/common"
        replace(common/"av1_dct_coeff_tokens.sv",'ram_style = "distributed" *) logic [17:0] levels',
                'ram_style = "block" *) logic [17:0] levels')
        if args.worker == "serial":
            replace(common/"av1_block_recon_ddr.sv",'ram_style="distributed" *) logic signed [17:0] coefficients',
                    'ram_style="block" *) logic signed [17:0] coefficients')
    # Keep RAW12 active line timing unchanged. Only diagnostic blanking changes.
    if (root/"camera").exists():
        pattern=root/"camera/rtl/imx477_pattern.sv"
        replace(pattern,"reg [12:0] line", "reg [15:0] line")
        replace(pattern,"line == 4667",f"line == {2334*args.period-1}")
        replace(root/"camera/rtl/imx477_av1_frontend.sv","TIMEOUT_CYCLES(25000000)",
                "TIMEOUT_CYCLES(125000000)")
    (root/"su65.txt").write_text(f"period={args.period} parts={' '.join(args.parts)}\n")


if __name__=="__main__":
    main()
