# Proposed same-clock exception for the V3 passive mailbox data only.
# Review instance, exact lane counts, 5 ns clock and full paths on the actual
# synthesis netlist before admitting this into a new QSF. The source-only
# candidate intentionally does not bind this fragment.
set p8_held_data [get_registers -nowarn {*stored_diag*endpoint*|pipelined_readout.held_response_data[*]}]
set p8_captured_data [get_registers -nowarn {*stored_diag*endpoint*|response_data[*]}]
if {[get_collection_size $p8_held_data] != 32 || [get_collection_size $p8_captured_data] != 32} {
    error "P8 V3 held-data multicycle must match exactly the 32 local source and destination registers"
}
set_multicycle_path -setup -end -from $p8_held_data -to $p8_captured_data 3
set_multicycle_path -hold -end -from $p8_held_data -to $p8_captured_data 2
