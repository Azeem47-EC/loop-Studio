gds read /candidate/design.gds
load PE_FMA_CELL_X1_5
select top cell
drc check
drc catchup
set n [drc list count total]
puts "LOOP_DRC_COUNT=$n"
foreach {why boxes} [drc listall why] {
    puts "DRC_WHY: $why :: [llength $boxes]"
    set idx 0
    foreach b $boxes {
        if {$idx < 8} {
            puts "DRC_BOX: $b"
        }
        incr idx
    }
}
cd /evidence
extract all
ext2spice lvs
ext2spice -o extracted_lvs.spice
ext2spice cthresh 0 rthresh 0
ext2spice -o extracted_pex.spice
lef write design.lef
quit -noprompt
