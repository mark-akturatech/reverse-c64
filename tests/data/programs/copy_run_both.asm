// copy_run_both: code copied to $C000 and run there also calls into the middle of a routine
// at its storage address (as a cruncher's copied decruncher calls back into its own storage
// copy). The source names that storage address inside the relocated block.
BasicUpstart2(start)
start:  ldx #0
copy:   lda payload,x
        sta $c000,x
        inx
        cpx #16
        bne copy
        jsr $c000
        rts
payload:
.pseudopc $c000 {
relocated:
        inc $d020
        jsr work                            // the run copy
        jsr payload + (mid - relocated)     // the storage copy, mid-routine
        rts
work:   ldx #2
mid:    dex
        bne mid
        rts
}
        .fill 16 - 15, $ea
