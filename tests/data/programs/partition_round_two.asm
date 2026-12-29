// resolve: the target of an indirect jump is found in round 2, so the partition changes once
// after round 1; the run's lineage records it and resolve does not run again for its own output
BasicUpstart2(start)
start:  lda #<later
        sta ptr
        lda #>later
        sta ptr+1
        jmp (ptr)
        .byte $ff, $ff, $ff
later:  inc $d020
        rts
ptr:    .word 0
