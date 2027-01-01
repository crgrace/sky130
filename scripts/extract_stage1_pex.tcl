# Magic Parasitic Extraction (C+CC or R+C+CC) script for SKY130 Stage-1 MDAC
# Env vars:
#   GDS_PATH       - flattened GDS input path
#   TOP_CELL       - top cell name
#   OUT_SPICE      - output SPICE netlist path
#   USE_EXTRESIST  - 0 for C+CC (default), 1 for R+C+CC via Magic `extresist`

set gds_path [expr {[info exists env(GDS_PATH)] ? $env(GDS_PATH) : "/workspace/scratch/stage1_mdac_top_flat.gds"}]
set top_cell [expr {[info exists env(TOP_CELL)] ? $env(TOP_CELL) : "gigasphere_stage1_mdac_top_sky130"}]
set out_spice [expr {[info exists env(OUT_SPICE)] ? $env(OUT_SPICE) : "/workspace/scratch/stage1_mdac_top_pex_ccc.spice"}]
set use_extresist [expr {[info exists env(USE_EXTRESIST)] ? $env(USE_EXTRESIST) : "0"}]

gds read $gds_path
load $top_cell
select top cell

extract do local
extract all

if {$use_extresist eq "1"} {
    puts "=== Running Magic extresist (R+C+CC) ==="
    ext2sim labels on
    ext2sim
    extresist tolerance 10
    extresist
}

ext2spice lvs
ext2spice cthresh 0
ext2spice rthresh 0
if {$use_extresist eq "1"} {
    ext2spice extresist on
}
ext2spice subcircuit top on
ext2spice -o $out_spice
puts "Wrote PEX netlist to $out_spice (USE_EXTRESIST=$use_extresist)"
quit -noprompt
