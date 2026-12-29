// call arguments: a printer reached from one site only, with A = 1: its word table is read at
// one constant index, so the table accessor starts at that entry, past the read's operand
BasicUpstart2(start)
start:  lda #1
        jsr print
        rts
print:  asl
        tay
        lda msgs,y
        sta $fb
        lda msgs+1,y
        sta $fc
        ldy #0
!:      lda ($fb),y
        beq done
        sta $0400,y
        iny
        bne !-
done:   rts
msgs:   .word m0, m1
        .encoding "screencode_upper"
m0:     .text "PRESS FIRE"
        .byte 0
m1:     .text "GAME OVER"
        .byte 0
