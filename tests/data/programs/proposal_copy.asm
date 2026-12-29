// proposals: a copy whose source runs over proven code (the copy is parked), and a copy whose
// second half another loop sends to the SID (two objects of different kinds under one copy).
BasicUpstart2(start)
start:  ldx #7
c1:     lda blk,x
        sta $c000,x
        dex
        bpl c1
        ldx #7
c2:     lda src,x
        sta $c100,x
        dex
        bpl c2
        ldx #3
s1:     lda src+4,x
        sta $d400,x
        dex
        bpl s1
        jsr tail
        rts
blk:    .byte 1, 2, 3, 4
tail:   inc $d020
        rts
src:    .byte $10, $20, $30, $40, $11, $22, $33, $44
