"""Stage the 30 fps SCU200 profile on top of the single-window eight-lane RTL."""
import argparse
from pathlib import Path
from shutil import copyfile
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from prepare import replace


def prefetch(root):
    mover = root/"rtl/common/pcie_queued_codec_transport.sv"
    replace(mover, "dispatch only one command at a time.", "pre-read the next command before current output.")
    replace(mover, "    phase_t phase;", """    phase_t phase;
    // The BAR holds the next accepted SQ entry until submit_ready. Read
    // that command while the first source is in flight. Only that read
    // can launch a second token. The result, capacity, write destination
    // and fence for the active SQ entry retain exclusive ownership.
    logic prefetching, pending_token, pending_bad;""")
    replace(mover, "            result_slot <= 0;", """            result_slot <= 0;
            prefetching <= 0;
            pending_token <= 0;
            pending_bad <= 0;""")
    replace(mover, "                    phase <= shape_ok ? READ_CMD : COMPLETE;", """                    pending_token <= 0;
                    pending_bad <= 0;
                    if (pending_bad) begin
                        result_status <= 8'd2;
                        phase <= COMPLETE;
                    end else if (pending_token && shape_ok) begin
                        address <= submit_destination[63:5];
                        phase <= FILL;
                    end else phase <= shape_ok ? READ_CMD : COMPLETE;""")
    replace(mover, "                    end else begin\n                        result_status <= 8'd2;", """                    end else if (prefetching) begin
                        prefetching <= 0;
                        pending_bad <= 1;
                        address <= destination;
                        phase <= FILL;
                    end else begin
                        result_status <= 8'd2;""")
    replace(mover, "else if (hevc_ready) phase <= FILL;", """else if (hevc_ready) begin
                           if (prefetching) pending_token <= 1;
                           prefetching <= 0;
                           phase <= FILL;
                       end""")
    replace(mover, "                      else if (bad_line) phase <= FAULT;\n                      else if (take_line)", """                      else if (bad_line) phase <= FAULT;
                      else if (first_byte && !av1_valid && submit_valid && shape_ok &&
                               !pending_token && !pending_bad) begin
                          prefetching <= 1;
                          address <= submit_source[63:5];
                          phase <= READ_CMD;
                      end else if (take_line)""")
    replace(mover, "                default: phase <= IDLE;\n            endcase", """                default: phase <= IDLE;
            endcase
            if (stopping) begin
                prefetching <= 0;
                pending_token <= 0;
                pending_bad <= 0;
            end""")


def stage(root, dc, refresh, key_refresh):
    camera = (root/"camera").exists()
    modules = ["fastentropy"] + (["fastdma"] if camera else [])
    for module in modules:
        subprocess.run([sys.executable, "-B", HERE/module/"apply.py", root], check=True)
    if camera:
        prefetch(root)
    worker = root/"rtl/common/av1_block_recon_ddr.sv"
    copyfile(HERE/"fastworker/worker.sv", worker)
    if dc or refresh:
        replace(worker, "parameter bit APPROX_DC = 1'b0", "parameter bit APPROX_DC = 1'b1")
    if refresh:
        replace(worker, "    if (APPROX_DC) begin : average",
                (HERE/"refresh.svh").read_text() + "\n    if (APPROX_DC) begin : average")
        replace(worker, "(!APPROX_DC && mixed)", "(allow_detail && mixed)")
        if key_refresh:
            replace(worker, "(allow_detail && mixed)", "((!inter || allow_detail) && mixed)")
    if not camera:
        (root/"su65.txt").write_text(f"replay=1 refresh={int(refresh)} full_key={int(key_refresh)}\n")
        return
    pattern = root/"camera/rtl/imx477_pattern.sv"
    # 2332 full lines plus a final shortened blanking line, 6,250,000 clocks.
    replace(pattern, "line == 11669", "line == 2332")
    replace(pattern, "column == 2678", "column == (line == 2332 ? 2571 : 2678)")
    (root/"su65.txt").write_text(f"ticks=6250000 approximate_dc={int(dc)} refresh={int(refresh)} full_key={int(key_refresh)} prefetch=1 result_bits=68\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dc", action="store_true")
    mode.add_argument("--refresh", action="store_true")
    mode.add_argument("--key-refresh", action="store_true")
    parser.add_argument("--prefetch-only", action="store_true")
    args = parser.parse_args()
    if args.prefetch_only:
        prefetch(args.root)
    else:
        stage(args.root, args.dc, args.refresh or args.key_refresh, args.key_refresh)
