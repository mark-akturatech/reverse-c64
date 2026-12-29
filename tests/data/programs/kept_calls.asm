// A call wrapped in saving and restoring the registers, in several routines (repeated-code D5).
.macro kept(effect) {
    pha
    txa
    pha
    tya
    pha
    ldx #effect
    jsr play
    pla
    tay
    pla
    tax
    pla
}
BasicUpstart2(start)
*=$0810
start:
    jsr jump
    jsr land
    jsr fall
    jsr one
    jsr two
    rts
jump:
    inc $0340
    kept(3)
    dec $0341
    rts
land:
    lda $0340
    beq land_on
    kept(1)
land_on:
    rts
fall:
    kept(0)
    kept(4)
    rts
play:
    lda table,x
    sta $d404
    rts
one:                    // two sites are not enough
    pha
    txa
    pha
    ldx #7
    jsr other
    pla
    tax
    pla
    rts
two:
    pha
    txa
    pha
    ldx #8
    jsr other
    pla
    tax
    pla
    rts
other:
    stx $0350
    rts
table:
    .byte 1, 2, 3, 4, 5
