// state: a store's reach per calling context, with one caller that does not know the pointer.
// As `reach_contexts`, and a third caller sets the high byte from a timer. The store reaches
// every cell, but only through that caller: the two others still give their own page each.
BasicUpstart2(start)
start:  lda #$00
        sta $fb
        lda #$40
        sta $fc
one:    jsr fill
        lda #$80
        sta $fb
        lda #$50
        sta $fc
two:    jsr fill
        lda $dc04
        sta $fc
three:  jsr fill
        rts
fill:   ldy $dc05
        lda #$11
store:  sta ($fb),y
        rts
