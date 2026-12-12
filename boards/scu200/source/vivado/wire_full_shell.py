"""Join regenerated LPDDR top-level board ports to the copied PCIe example."""
import pathlib
import re
import sys


def replace_once(pattern, replacement, source):
    updated, matches = re.subn(pattern, replacement, source, flags=re.MULTILINE | re.DOTALL)
    if matches != 1:
        raise ValueError(f"expected one source location for {pattern!r}, found {matches}")
    return updated


def main():
    memory_hdl, app_hdl, top_hdl, output_directory = map(pathlib.Path, sys.argv[1:])
    memory = memory_hdl.read_text()
    app = app_hdl.read_text()
    top = top_hdl.read_text()
    memory_ports = dict(
        (name, f"{direction} {width or ''} {name}".replace("  ", " "))
        for direction, width, name in re.findall(
            r"^\s*(input|output|inout)\s+(\[[^\]]+\])?\s*(\w+)\s*;", memory, re.MULTILINE
        )
    )
    app_instance = re.search(r"^  lite_dma lite_dma_i \((.*?)^  \);", app, re.MULTILINE | re.DOTALL)
    if not memory_ports or app_instance is None:
        raise ValueError("missing generated memory ports or lean PCIe application instance")
    app_wiring = dict(re.findall(r"\.(\w+)\(([^()]+)\)", app_instance[1]))
    app_wiring["pcie_user_clk"] = app_wiring.pop("clk")
    original_reset = app_wiring.pop("reset")
    if "pcie_recovery_ack" in memory_ports:
        app_wiring["pcie_recovery_request"] = "cfg_flr_in_process[0] || !user_lnk_up"
        if "pcie_requester_link_reset" in memory_ports:
            app_wiring["pcie_requester_link_reset"] = "user_reset"
        else:
            app_wiring["pcie_recovery_request"] = original_reset
        app_wiring["pcie_recovery_ack"] = "codec_recovery_ack"
        app = replace_once(
            r"^assign cfg_flr_done\[0\] = [^;]+;",
            """wire codec_recovery_ack;
reg codec_flr_reported;
always @(posedge user_clk) begin
  if (user_reset || !cfg_flr_in_process[0])
    codec_flr_reported <= 1'b0;
  else if (codec_recovery_ack)
    codec_flr_reported <= 1'b1;
end
assign cfg_flr_done[0] = cfg_flr_in_process[0] && codec_recovery_ack && !codec_flr_reported;""",
            app,
        )
    else:
        app_wiring["pcie_user_reset"] = original_reset
    if "cc_last" in memory_ports and "cc_user" in memory_ports:
        app_wiring.pop("max_payload")
        app_wiring.pop("max_read_request")
        for pin in ("last", "user"):
            hardware_port = f"s_axis_cc_t{pin}"
            app_wiring[f"cc_{pin}"] = hardware_port
            app = replace_once(rf"^[ \t]*assign {hardware_port} = [^;]+;\n", "", app)
    if not app_wiring.keys() <= memory_ports.keys():
        raise ValueError(f"unmatched PCIe wires: {app_wiring.keys() - memory_ports.keys()}")
    camera_link = {name: decl for name, decl in memory_ports.items() if name.startswith("cam_link_")}
    board_ports = {name: decl for name, decl in memory_ports.items()
                   if name not in app_wiring and name not in camera_link}
    camera_ports = {
        **{name: f"input {name}" for name in ("sys_diff_clock_clk_p", "sys_diff_clock_clk_n", "mipi_clk_p", "mipi_clk_n")},
        **{name: f"input [1:0] {name}" for name in ("mipi_data_p", "mipi_data_n")},
        **{name: f"output {name}" for name in ("camera_power", "camera_aux", "camera_power2", "camera_aux2")},
        **{name: f"inout {name}" for name in ("camera_sda", "camera_scl", "camera_sda2", "camera_scl2")},
    } if camera_link else {}
    board_ports.update(camera_ports)
    declarations = ",\n".join("  " + decl for decl in board_ports.values())
    app = replace_once(r"(^  input\s+user_clk,.*?)(^\);)", r"\1,\n" + declarations + r"\n\2", app)
    top = replace_once(r"(^  input\s+sys_rst_n\s*?$)", r"\1,\n" + declarations, top)
    board_instance = ",\n".join(f"    .{name}({name})" for name in board_ports)
    top = replace_once(r"(^  pcie_app_uscale pcie_app_uscale_i \(\n)", r"\1" + board_instance + ",\n", top)
    connections = {**app_wiring, **{name: name for name in board_ports | camera_link}}
    mapping = ",\n".join(f"    .{name}({connections[name]})" for name in memory_ports)
    platform = f"  microblaze_v_preset_wrapper codec_platform (\n{mapping}\n  );"
    if camera_link:
        wires = "\n".join("  " + re.sub(r"^\w+", "wire", decl) + ";" for decl in camera_link.values())
        camera_wiring = {name.removeprefix("cam_link_"): name for name in camera_link}
        clock_inputs = {"sys_diff_clock_clk_p", "sys_diff_clock_clk_n"}
        camera_wiring.update({name: name for name in camera_ports if name not in clock_inputs})
        camera_mapping = ",\n".join(f"    .{port}({net})" for port, net in camera_wiring.items())
        clocks = """  wire shared_ref200_unbuffered;
  IBUFDS shared_ref200_input (.I(sys_diff_clock_clk_p), .IB(sys_diff_clock_clk_n),
                             .O(shared_ref200_unbuffered));
  BUFG shared_ref200_buffer (.I(shared_ref200_unbuffered), .O(cam_link_ref200));"""
        camera_module = "imx477_av1_frontend"
        if "source_frame_id" in camera_wiring:
            camera_module += " #(.FRAME_METADATA(1))"
        platform = f"{wires}\n{clocks}\n{platform}\n  {camera_module} imx477_live (\n{camera_mapping}\n  );"
    app = replace_once(r"^  lite_dma lite_dma_i \(.*?^  \);", platform, app)
    (output_directory / "pcie_app_codec_board.v").write_text(app)
    (output_directory / "pcie_codec_board_top.v").write_text(top)
    print(f"PLATFORM_SHELL_WIRED signals={len(app_wiring)} board_ports={len(board_ports)}")


if __name__ == "__main__":
    main()
