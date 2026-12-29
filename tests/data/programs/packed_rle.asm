// split_packed: a run-length unpacker. The stream is (count, value) pairs, a zero count ends
// it. The bytes after the stream are another table the program reads on its own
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
        jsr unrle
        ldx #3
!:      lda after,x
        sta $d020
        dex
        bpl !-
        rts
unrle:  ldy #0
        lda (src),y
        tax
        beq done
        iny
        lda (src),y
        dey
fill:   sta (dst),y
        inc dst
        bne f1
        inc dst+1
f1:     dex
        bne fill
        clc
        lda src
        adc #2
        sta src
        bcc unrle
        inc src+1
        bne unrle
done:   rts
packed: .byte 5, $11, 200, $22, 3, $33, 48, $44, 0
after:  .byte 1, 2, 3, 4
