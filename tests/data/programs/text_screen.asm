// Screen-code strings copied to the screen up to a $FF terminator. The second string holds
// $A0 (a reversed space), which no character of the encoding maps back to exactly.
BasicUpstart2(start)

.encoding "screencode_upper"

start:  ldx #0
!:      lda title,x
        cmp #$ff
        beq second
        sta $0400,x
        inx
        bne !-
second: ldx #0
!:      lda status,x
        cmp #$ff
        beq done
        sta $0428,x
        inx
        bne !-
done:   rts

title:  .text "HELLO WORLD"
        .byte $ff
status: .text "SCORE"
        .byte $a0
        .text "LIVES"
        .byte $ff
