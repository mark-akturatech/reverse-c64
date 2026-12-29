// state: an operand the program counts in never settles: its one `INC` reads every value stored
// so far and stores one more, a whole sweep of the program per value, and `lag` copies it a
// sweep behind. After six sweeps only those two cells are pinned (to unknown here); the operand
// of `two` keeps its values. Before, twelve sweeps gave up every patched cell with them and X at
// `use` was unknown
BasicUpstart2(start)
start:  jsr show            // reads the operand of `two` before this run stores it
        lda #$01
        sta two+1
        lda ctr+1
        sta lag+1           // last sweep's values
        inc ctr+1
ctr:    lda #$00
lag:    ldy #$00
        rts
show:
two:    ldx #$00
use:    stx $d020
        rts
