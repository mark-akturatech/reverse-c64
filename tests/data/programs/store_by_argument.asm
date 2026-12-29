// A routine that stores at the index its caller brings writes one byte a call; the loop that
// steps its own index fills the table.
BasicUpstart2(start)
start:  jsr wipe
        ldx #3
slot:   jsr reset
        dex
        bpl slot
        rts

reset:  lda #7
        sta $0400,x
        rts

wipe:   ldy #9
        lda #1
byte:   sta $0500,y
        dey
        bpl byte
        rts
