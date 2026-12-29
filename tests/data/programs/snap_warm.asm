// warm start: a snapshot like snap_banks_basic, plus `orphan`, which nothing reaches until a
// directive pins it as an entry; it calls `under` from a new call site, so the warm run must
// recompute `under` too (a new calling context), and its records must equal a cold run's
* = $8000
start:  lda $01
        and #$fe          // BASIC out: RAM at $A000-$BFFF
        sta $01
        jsr under
        jmp start
orphan: ldx #2
        jsr under
        rts
* = $a000
under:  lda table,x
        sta $d020
        rts
table:  .byte 1, 2, 3, 4
