if {[version -short] ne "2026.2"} {
    error "Expected Vivado 2026.2, found [version -short]"
}
set part xcsu200p-sbva1024-2-e
if {[llength [get_parts -quiet $part]] != 1} {
    error "Missing Vivado device support for $part"
}
puts "Available part: $part"
