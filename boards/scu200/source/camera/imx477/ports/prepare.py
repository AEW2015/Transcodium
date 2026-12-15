"""Create an isolated SCU200 build tree from the actual cam5 RTL snapshot."""
import argparse
from pathlib import Path
import os
import shutil
import share_dct
import subprocess
from store.apply import stage as stage_store

HERE = Path(__file__).resolve().parent
CAMERA = HERE.parent
SOURCE = Path(os.getenv("SCU200_TRANSCODE_SOURCE", CAMERA.parents[1])).resolve()


def replace(path, before, after):
    text = path.read_text()
    if text.count(before) != 1:
        raise ValueError(f"{path}: expected exactly one {before!r}")
    path.write_text(text.replace(before, after))


def enable_pattern(cam):
    """Keep the real CSI path and add an independent, VIO-selected RAW12 source."""
    ip = cam / "camera-ip.tcl"
    replace(ip, "CONFIG.C_PROBE_OUT0_WIDTH 8", "CONFIG.C_PROBE_OUT0_WIDTH 9")
    shutil.copy2(HERE / "pattern/imx477_pattern.sv", cam / "rtl")
    with ip.open("a") as tcl:
        tcl.write("\nadd_files [file join $camera_source rtl imx477_pattern.sv]\n")
    front = cam / "rtl/imx477_av1_frontend.sv"
    replace(front, "wire [7:0] control;", "wire [8:0] control;")
    replace(front, "wire video_reset = !camera_power_sync[1];", """wire test_pattern;
    xpm_cdc_single #(.DEST_SYNC_FF(3), .SRC_INPUT_REG(1)) pattern_cdc (
        .src_clk(ref200), .src_in(control[8]), .dest_clk(clk), .dest_out(test_pattern)
    );
    wire video_reset = !(camera_power_sync[1] || test_pattern);""")
    # Keep the selector out of the CSI IP's asynchronous reset path. The
    # sensor enable already passes through a two-flop synchronizer. Pattern
    # startup deasserts camera power before selecting synthetic data.
    replace(front, "imx477_video video (", "imx477_video video (.test_pattern, .sensor_on(camera_power_sync[1]),")
    video = cam / "rtl/imx477_frame.v"
    replace(video, "module imx477_video(", "module imx477_video(\n    input wire test_pattern, sensor_on,")
    replace(video, "imx477_csi receiver(", """wire [23:0] csi_data, pattern_data;
    wire csi_valid, csi_sof, csi_eol, pattern_valid, pattern_sof, pattern_eol;
    imx477_pattern pattern(.clk(clk), .reset(!test_pattern), .raw(pattern_data),
        .raw_valid(pattern_valid), .raw_sof(pattern_sof), .raw_eol(pattern_eol));
    assign {raw, raw_valid, raw_sof, raw_eol} = test_pattern ?
        {pattern_data, pattern_valid, pattern_sof, pattern_eol} :
        {csi_data, csi_valid, csi_sof, csi_eol};
    imx477_csi receiver(""")
    replace(video, ".video_aresetn(!reset)", ".video_aresetn(sensor_on)")
    for signal, old, new in (("tdata", "raw", "csi_data"), ("tlast", "raw_eol", "csi_eol"),
                             ("tuser", "raw_sof", "csi_sof"), ("tvalid", "raw_valid", "csi_valid")):
        replace(video, f".video_out_{signal}({old})", f".video_out_{signal}({new})")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("out", type=Path)
    p.add_argument("--source", type=Path, default=Path(os.getenv("SCU200_CAM5_SOURCE", SOURCE)))
    p.add_argument("--mode", choices=["replay", "paired-overlap", "paired-pattern", "paired-fast"], default="replay")
    p.add_argument("--store", choices=["bram", "bram96", "bram136", "bram192", "mixed192", "uram"], default="bram")
    p.add_argument("--stage", choices=["wire", "synth", "route"], default="synth")
    p.add_argument("--tiles", type=int, choices=(1, 2), default=2)
    p.add_argument("--dct", choices=("parallel", "shared", "serial", "wide", "realtime", "fastdc", "refresh", "keyrefresh", "quality90", "quality90g30"), default="parallel")
    p.add_argument("--fabric", choices=("smc", "split"), default="smc")
    p.add_argument("--read-window", type=int, choices=(1, 2, 4), default=1)
    a = p.parse_args()
    realtime = a.dct in ("realtime", "fastdc", "refresh", "keyrefresh", "quality90", "quality90g30")
    if realtime and a.store != "bram192":
        p.error("30 fps profiles require the single-window 192 KiB buffer")
    worker = "wide" if realtime else a.dct
    mixed = a.store == "mixed192"
    if mixed:
        if a.dct != "wide":
            p.error("mixed192 uses the eight-lane camera profile")
        a.store = "bram192"
    replay_worker = realtime and a.mode == "replay"
    if replay_worker and a.dct in ("quality90", "quality90g30") and a.read_window == 1:
        p.error("quality90 PCIe replay needs --read-window 2 or 4")
    if worker in ("serial","wide") and (a.tiles != 1 or a.fabric != "split" or
                               (not replay_worker and (a.mode != "paired-fast" or a.read_window != 1)) or
                               a.store not in ("bram", "bram96", "bram136", "bram192")):
        p.error("serial and wide require paired-fast with one BRAM tile, split fabric and one read")
    if a.tiles != 1 and a.store in ("bram136","bram192"):
        p.error("136 and 192 KiB per writer are for the one-tile profile")
    if a.mode in ("paired-pattern", "paired-fast") and a.store == "uram":
        p.error("The free-running pattern requires the always-ready compact frontend")
    out = a.out.resolve()
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        p.error("Choose a new or empty staging directory")
    for tree in ("rtl", "vivado"):
        source = (a.source / tree).resolve(strict=True)
        if out.is_relative_to(source):
            p.error(f"Choose an output directory outside {source}")
    for tree in ("rtl", "vivado"):
        shutil.copytree(a.source / tree, out / tree, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    v = out / "vivado"
    shutil.copy2(HERE / "compact_shell.tcl", v)
    bd = v / "lpddr_interface.tcl"
    replace(bd, "set existing [get_property CONFIG.NUM_SI $smart]",
            "source $platform/compact_shell.tcl\nset existing 0")
    replace(bd, "foreach n {0 1} {", "foreach n {0} {")
    replace(bd, "CONFIG.READ_WINDOW $credits", f"CONFIG.READ_WINDOW {a.read_window}")
    if a.fabric == "split":
        subprocess.run(["patch", "--batch", "--forward", "--no-backup-if-mismatch", "--fuzz=0", "-p1", "-i",
                        HERE / "split-ports.patch"], cwd=v, check=True)
        replace(v / "compact_shell.tcl", "LPDDR S0 only", "direct codec LPDDR S1")
    if a.tiles == 1:
        subprocess.run(["patch", "--batch", "--forward", "--no-backup-if-mismatch", "--fuzz=0", "-p1", "-i",
                        HERE / "single-tile.patch"], cwd=out / "rtl", check=True)
    if a.store != "uram":
        stage_store(out)
    if a.dct in ("shared", "serial", "wide", "realtime", "fastdc", "refresh", "keyrefresh", "quality90", "quality90g30"):
        assets = Path(os.getenv("SCU200_AV1_FIXED_ASSETS", SOURCE / "work/av1-full-picture/xsim")).resolve()
        os.environ["SCU200_AV1_FIXED_ASSETS"] = str(assets)
        share_dct.stage(out, assets)
    if a.store in ("bram96", "bram136", "bram192"):
        # Combine the two 96 KiB banks for a single column, while keeping
        # the external AXI wrapper configuration and the 192 KiB OBU check.
        if a.store in ("bram136","bram192"):
            replace(out / "rtl/prores/prores_av1_fixed_axi.sv",
                    ".TILE_ADDRESS_WIDTH(FULL_PICTURE ? FULL_TILE_ADDRESS_WIDTH : 13)",
                    ".TILE_ADDRESS_WIDTH(FULL_PICTURE ? 18 : 13)")
        width, kib = (17 if a.store == "bram96" else 18), int(a.store[4:])
        writer = out / "rtl/common/tile_bytes.sv"
        replace(writer, "wire writing_carry", f"""localparam int LIMIT = AW == {width} ? {kib}*1024 : 1 << AW;
    wire full = size >= (AW+1)'(LIMIT);
    wire writing_carry""")
        replace(writer, "APPEND && !size[AW]", "APPEND && !full")
        replace(writer, "APPEND: if (size[AW])", "APPEND: if (full)")
        replace(writer, "data [0:(1<<AW)-1]", "data [0:LIMIT-1]")
    if a.mode != "replay":
        cam = out / "camera"
        shutil.copytree(CAMERA / "rtl", cam / "rtl")
        for f in ("camera-ip.tcl", "camera-io.xdc"):
            shutil.copy2(CAMERA / f, cam)
        ip = cam / "camera-ip.tcl"
        text = ip.read_text()
        replace(ip, text[text.index("create_ip -name v_demosaic"):text.index("create_ip -name vio")],
                """add_files [file join $camera_source rtl imx477_compact_demosaic.sv]
set_property verilog_define [concat [get_property verilog_define [get_filesets sources_1]] SCU200_COMPACT_DEMOSAIC] [get_filesets sources_1]
""")
        if a.store != "uram":
            replace(ip, " CONFIG.CMN_NUM_LANES", " CONFIG.CSI_BUF_DEPTH 1024\n CONFIG.CMN_NUM_LANES")
        if a.mode in ("paired-pattern", "paired-fast"):
            enable_pattern(cam)
        if a.mode == "paired-fast":
            # CPR3 serializes the AV1 and raw result in one codec stream.
            # Double the synthetic vertical blanking interval between starts.
            pattern = cam / "rtl/imx477_pattern.sv"
            replace(pattern, "column = 0, line = 0;", "column = 0;\n    reg [12:0] line = 0;")
            replace(pattern, "line == 2333", "line == 4667")
    if worker in ("serial","wide"):
        opts = ["--dual-window"] if a.store == "bram136" else []
        if replay_worker:
            opts += ["--parts", "worker", "dct", "entropy"]
        if mixed:
            opts = ["--mixed-windows"]
        subprocess.run(["python3", "-B", HERE/"su65/apply.py", out, "--worker", worker, *opts], check=True)
        if realtime:
            options = {"fastdc": ["--dc"], "refresh": ["--refresh"], "keyrefresh": ["--key-refresh"]}.get(a.dct, [])
            subprocess.run(["python3", "-B", HERE/"su65/realtime.py", out, *options], check=True)
            if a.dct in ("quality90", "quality90g30"):
                subprocess.run(["python3", "-B", HERE/"su65/quality90/apply.py", out], check=True)
                if a.dct == "quality90g30":
                    subprocess.run(["python3", "-B", HERE/"su65/quality90/periodic.py", out], check=True)
                    with (out / "su65.txt").open("a") as profile:
                        profile.write("period=30\n")
    if a.stage == "synth":
        replace(v / "full_shell.tcl", "launch_runs impl_1 -to_step write_bitstream -jobs $jobs", """
launch_runs synth_1 -jobs $jobs
wait_on_run synth_1
open_run synth_1
report_utilization -hierarchical -file synthesis_hierarchy.rpt
report_utilization -file synthesis_utilization.rpt
puts SCU200_COMPACT_SYNTH_PASS
exit""")
    (out / "pcie-only.xdc").write_text("".join((CAMERA / "scu200-revb.xdc").read_text().splitlines(True)[:5]))


if __name__ == "__main__":
    main()
