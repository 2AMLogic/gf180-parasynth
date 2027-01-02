# ORFS SYNTH_SCRIPT wrapper: stock synth.tcl with yosys `clockgate` inserted just before flip-flop
# mapping, then the `signed` strip that ../gf180_7t/synth_unsigned.tcl does. Enabled registers that share
# an enable get one integrated clock gate instead of a hold mux per bit.
set fh [open $::env(SCRIPTS_DIR)/synth.tcl r]; set body [read $fh]; close $fh
set anchor "# Technology mapping of flip-flops\n"
if { [regexp -all -- $anchor $body] != 1 } { error "synth_clockgate.tcl: anchor not found exactly once" }
regsub -- $anchor $body "log_cmd clockgate -pos gf180mcu_fd_sc_mcu7t5v0__icgtp_4 E:CLK:Q -tie_lo TE -min_net_size 8\nopt_clean -purge\n$anchor" body
eval $body
set nl $::env(RESULTS_DIR)/1_2_yosys.v
set fh [open $nl r]; set txt [read $fh]; close $fh
regsub -all -line {^(\s*(?:input|output|inout|wire|reg)\s+)signed\s+} $txt {\1} txt
set fh [open $nl w]; puts -nonewline $fh $txt; close $fh
