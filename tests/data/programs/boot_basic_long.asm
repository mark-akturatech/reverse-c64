// boot-runs: a BASIC boot file of 25 blocks. `LOAD"*",8,1` ends at READY. with the BASIC line
// in memory, and only a `RUN` starts it (the boot run's RUN rule); it then shows a black border
// and waits. Long enough that a LOAD the emulator cuts short (VICE 3.10 disturbed by a read of
// CIA 1 through the CPU's view) leaves it truncated.
BasicUpstart2(start)
start:  lda #$00
        sta $d020
wait:   jmp wait
pad:    .fill 6000, i & $ff
