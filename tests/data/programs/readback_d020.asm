// state: a colour register reads its top nybble as 1, so the stored $05 reads back $F5 and
// the BEQ never branches; the fall-through is the path the hardware takes
BasicUpstart2(start)
start:  lda #$05
        sta $d020
        lda $d020
        cmp #$05
        beq same
        inc $d021
        rts
same:   dec $d021
        rts
