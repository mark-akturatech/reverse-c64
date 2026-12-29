// call arguments: a printer takes a message number in A, doubles it into an index into a
// word table of string pointers, and copies the zero-terminated string to the screen. Four
// sites call it with A = 0..3, one with A read from the keyboard port (unknown)
BasicUpstart2(start)
start:  lda #0
        jsr print
        lda #1
        jsr print
        lda #2
        jsr print
        lda #3
        jsr print
        lda $dc01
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
msgs:   .word m0, m1, m2, m3
        .encoding "screencode_upper"
m0:     .text "PRESS FIRE"
        .byte 0
m1:     .text "GAME OVER"
        .byte 0
m2:     .text "GET READY"
        .byte 0
m3:     .text "HIGH SCORE"
        .byte 0
