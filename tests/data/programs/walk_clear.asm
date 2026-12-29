// state: a four-page clear. X counts the pages and `INC $fc` steps the pointer's high byte
// once per count, so at the store the high byte is `$04` plus 0..3 and the store reaches the
// screen's four pages and nothing else. The join at the loop head alone would let the high
// byte grow a value per visit to unknown, and the store would reach every cell.
BasicUpstart2(start)
start:  lda #$00
        sta $fb
        lda #$04
        sta $fc
        lda #$20
        ldy #$00
        ldx #$04
store:  sta ($fb),y
        iny
        bne store
        inc $fc
        dex
        bne store
after:  rts
