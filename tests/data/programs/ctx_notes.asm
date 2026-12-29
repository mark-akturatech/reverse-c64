// instruction notes: a counted copy, a fill, a colour through a shadow cell, compares after
// a screen load and against a plain cell, a row of spaces bounded by a column count, a KERNAL
// output call, and a printer that copies a string chosen by number to the screen
BasicUpstart2(start)
start:  ldx #5
copy:   lda src,x
        sta dst,x
        dex
        bpl copy
        lda #0
        ldy #15
fill:   sta buf,y
        dey
        bpl fill
        lda #$07
        sta shadow
        jsr frame
        ldx #0
row:    lda #$20
        sta $0400,x
        inx
        cpx #40
        bne row
        lda $0400
        cmp #$20
        bne !+
        inc count
!:      lda plain
        cmp #$28
        bcc !+
        inc count
!:      lda #0
        jsr print
        lda #2
        jsr print
        lda #$41
        jsr $ffd2
        rts
frame:  lda shadow
        sta $d020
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
        sta $0428,y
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
        .encoding "petscii_upper"
src:    .byte 1, 2, 3, 4, 5, 6
dst:    .fill 6, 0
buf:    .fill 16, $ff
shadow: .byte 0
count:  .byte 0
plain:  .byte $10
