// Five zero-terminated messages reached through a lo/hi table and printed with CHROUT.
// One message holds a colour control code. Nothing switches to lower case, so the text is
// upper-case PETSCII.
BasicUpstart2(start)

.encoding "petscii_upper"

start:  ldx #0
        jsr print
        ldx #1
        jsr print
        ldx #2
        jsr print
        ldx #3
        jsr print
        ldx #4
        jsr print
        rts

print:  lda msg_lo,x
        sta $fb
        lda msg_hi,x
        sta $fc
        ldy #0
!:      lda ($fb),y
        beq done
        jsr $ffd2
        iny
        bne !-
done:   rts

msg_lo: .byte <m0, <m1, <m2, <m3, <m4
msg_hi: .byte >m0, >m1, >m2, >m3, >m4

m0:     .text "PRESS FIRE TO START"
        .byte 0
m1:     .text "GAME OVER"
        .byte 0
m2:     .byte $1c
        .text "DANGER AHEAD"
        .byte 0
m3:     .text "PLAYER ONE READY"
        .byte 0
m4:     .text "HIGH SCORE 000000"
        .byte 0
