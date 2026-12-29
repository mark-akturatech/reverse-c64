// split_packed: the same unpacker with an end test that never fires (the stream has no zero
// count before the program's last byte, and the unpacker walks on past it)
BasicUpstart2(start)
.label src = $fb
.label dst = $fd
start:  lda #<packed
        sta src
        lda #>packed
        sta src+1
        lda #<$c000
        sta dst
        lda #>$c000
        sta dst+1
        ldx #3
!:      lda after,x
        sta $d020
        dex
        bpl !-
        jsr unrle
        rts
unrle:  ldy #0
        lda (src),y
        tax
        iny
        lda (src),y
        dey
fill:   sta (dst),y
        inc dst
        bne f1
        inc dst+1
f1:     dex
        bne fill
        jmp unrle
packed: .byte 5, $11, 200, $22, 3, $33
after:  .byte 1, 2, 3, 4
