// text values: two zero-terminated PETSCII strings in one block printed with CHROUT from an
// index nothing bounds (one object, two strings), and a screen-code string holding $A0 (a
// reversed space) copied to the screen up to its $FF terminator
BasicUpstart2(start)
start:  ldx $dc01
print:  lda msgs,x
        beq shown
        jsr $ffd2
        inx
        bne print
shown:  ldx #0
!:      lda status,x
        cmp #$ff
        beq done
        sta $0400,x
        inx
        bne !-
done:   rts
        .encoding "petscii_upper"
msgs:   .text "PRESS FIRE"
        .byte 0
        .text "GAME OVER"
        .byte 0
        .encoding "screencode_upper"
status: .text "SCORE"
        .byte $a0
        .text "LIVES"
        .byte $ff
