// state: a store to an unknown address spares every byte of a walked instruction, not only
// the bytes some store can reach. The fill reaches four cells of `buf`, but by its operand
// alone it could reach the low byte of the `JMP` operand, so the jump is read through the
// state; its high byte is in no store's reach. Read as unknown after the store through the
// pointer, the jump goes nowhere and `t1` is never reached
BasicUpstart2(start)
.label ptr = $fb
buf:    .fill $100, 0
start:  ldx #$03
        lda #$00
fill:   sta j-254,x
        dex
        bpl fill
        lda $dc04
        sta ptr
        lda $dc05
        sta ptr+1
        ldy #$00
        tya
        sta (ptr),y
j:      jmp t1
        .byte 0, 0
t1:     inc $d020
        rts
