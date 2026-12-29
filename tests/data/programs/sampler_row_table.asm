// samplers: the screen row table, `$0400 + 40 * i` as a low and a high column, read with a
// row number the loop bounds
BasicUpstart2(start)
.label p = $fb
start:  ldx #24
!:      lda row_lo,x
        sta p
        lda row_hi,x
        sta p+1
        ldy #0
        lda #$20
        sta (p),y
        dex
        bpl !-
        rts
row_lo: .fill 25, <($0400 + i * 40)
row_hi: .fill 25, >($0400 + i * 40)
