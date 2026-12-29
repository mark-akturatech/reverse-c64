// state: a store to an unknown address does not change the program's own instructions. The
// indexed store to `buf` could reach 256 cells by its operand alone, so the code after it is
// read through the state; after the store through the unknown pointer that state knows no
// memory. The operand of `STA target` must still be `target`: read as unknown, the store
// itself would be one more store to an unknown address and `target` would never get its $07
BasicUpstart2(start)
.label ptr = $fb
buf:    .fill 4, 0
start:  ldx #$03
        lda #$00
fill:   sta buf,x
        dex
        bpl fill
        lda $dc04
        sta ptr
        lda $dc05
        sta ptr+1
        ldy #$00
        tya
        sta (ptr),y
        lda #$07
        sta target
after:  lda target
        cmp #$07
        beq done
        inc $d020
done:   rts
target: .byte 0
