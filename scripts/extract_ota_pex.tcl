# Magic RC/CC Parasitic Extraction (PEX) script for SKY130 Tier-A Telescopic OTA
# Usage: magic -dnull -noconsole -rcfile $PDKPATH/libs.tech/magic/sky130A.magicrc extract_ota_pex.tcl
set gds_path [expr {[info exists env(GDS_PATH)] ? $env(GDS_PATH) : "/workspace/scratch/gigasphere_tierA_telescopic_ota_strip_sky130.gds"}]
set top_cell [expr {[info exists env(TOP_CELL)] ? $env(TOP_CELL) : "gigasphere_tierA_telescopic_ota_strip_sky130"}]
set out_spice [expr {[info exists env(OUT_SPICE)] ? $env(OUT_SPICE) : "/workspace/scratch/ota_strip_pex.spice"}]

gds read $gds_path
load $top_cell
flatten ${top_cell}_flat
load ${top_cell}_flat
cellname delete $top_cell
cellname rename ${top_cell}_flat $top_cell

extract do local
extract all
ext2spice lvs
ext2spice cthresh 0
ext2spice rthresh 0
ext2spice extresist on
ext2resist
ext2spice -o $out_spice
puts "Wrote PEX netlist to $out_spice"
quit -noprompt
