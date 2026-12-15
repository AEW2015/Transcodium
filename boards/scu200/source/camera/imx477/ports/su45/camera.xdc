# Proposed XCSU45P-SBVD529-2-I board. HP bank 27. Both clock and
# two-lane D-PHY assignments follow the SU60P SBVD529 camera pinout.
set_property PACKAGE_PIN H19 [get_ports sys_diff_clock_clk_p]
set_property PACKAGE_PIN G20 [get_ports sys_diff_clock_clk_n]
set_property IOSTANDARD LVDS [get_ports {sys_diff_clock_clk_p sys_diff_clock_clk_n}]
create_clock -name dphy_ref200 -period 5.000 [get_ports sys_diff_clock_clk_p]

# Reserve L19 for the DCI resistor. The CSI-2 IP sets MIPI_DPHY_DCI.
set_property PACKAGE_PIN M20 [get_ports mipi_clk_p]
set_property PACKAGE_PIN M21 [get_ports mipi_clk_n]
set_property PACKAGE_PIN P22 [get_ports {mipi_data_p[0]}]
set_property PACKAGE_PIN P23 [get_ports {mipi_data_n[0]}]
set_property PACKAGE_PIN L21 [get_ports {mipi_data_p[1]}]
set_property PACKAGE_PIN L22 [get_ports {mipi_data_n[1]}]

# HD bank 47 at 3.3 V. Both open-drain buses require external pull-ups.
set_property PACKAGE_PIN B17 [get_ports resetn]
set_property PACKAGE_PIN D17 [get_ports camera_power]
set_property PACKAGE_PIN D18 [get_ports camera_aux]
set_property PACKAGE_PIN E15 [get_ports camera_sda]
set_property PACKAGE_PIN E16 [get_ports camera_scl]
set_property PACKAGE_PIN F16 [get_ports camera_power2]
set_property PACKAGE_PIN E17 [get_ports camera_aux2]
set_property PACKAGE_PIN A18 [get_ports camera_sda2]
set_property PACKAGE_PIN A19 [get_ports camera_scl2]
set_property IOSTANDARD LVCMOS33 [get_ports {resetn camera_power camera_aux camera_sda camera_scl camera_power2 camera_aux2 camera_sda2 camera_scl2}]
set_false_path -quiet -to [get_pins -hier -quiet -regexp {^.*/camera_power_sync_reg\[0\]/D$}]

# HD bank 67 at 1.8 V. One continuous forwarded clock and 14 outputs.
set_property PACKAGE_PIN H3 [get_ports byte_clk]
set_property PACKAGE_PIN N3 [get_ports {byte_data[0]}]
set_property PACKAGE_PIN N2 [get_ports {byte_data[1]}]
set_property PACKAGE_PIN L2 [get_ports {byte_data[2]}]
set_property PACKAGE_PIN M2 [get_ports {byte_data[3]}]
set_property PACKAGE_PIN L6 [get_ports {byte_data[4]}]
set_property PACKAGE_PIN L5 [get_ports {byte_data[5]}]
set_property PACKAGE_PIN K4 [get_ports {byte_data[6]}]
set_property PACKAGE_PIN K3 [get_ports {byte_data[7]}]
set_property PACKAGE_PIN J3 [get_ports byte_valid]
set_property PACKAGE_PIN P4 [get_ports byte_first]
set_property PACKAGE_PIN P5 [get_ports byte_last]
set_property PACKAGE_PIN J1 [get_ports byte_key]
set_property PACKAGE_PIN K1 [get_ports byte_abort]
set_property PACKAGE_PIN K2 [get_ports error]
set_property IOSTANDARD LVCMOS18 [get_ports {byte_* error}]
set_property DRIVE 8 [get_ports {byte_* error}]
set_property SLEW FAST [get_ports {byte_* error}]

# Reference the actual forwarding register after ODDRE1 mapping. The
# receiver samples on the rising edge of the inverted forwarded clock.
set byte_launch [all_fanin -to [get_ports byte_clk] -flat -startpoints_only -only_cells]
set byte_source [get_pins -of_objects $byte_launch -filter {REF_PIN_NAME == C || REF_PIN_NAME == CLK}]
create_generated_clock -name byte_forwarded -source $byte_source -divide_by 1 -invert [get_ports byte_clk]
# Provisional board contract. Assume 0.50 ns receiver setup and hold
# plus at most 0.10 ns relative flight skew between clock and each output.
set byte_pins [get_ports {byte_data[*] byte_valid byte_first byte_last byte_key byte_abort error}]
set_output_delay -clock [get_clocks byte_forwarded] -max 0.60 $byte_pins
set_output_delay -clock [get_clocks byte_forwarded] -min -0.60 $byte_pins
