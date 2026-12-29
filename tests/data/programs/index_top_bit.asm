// A table read by an index that carries its top bit: the operand lies $80 below the table, in
// the middle of whatever code is there. A loop down to 0 reads the table at its true base.
BasicUpstart2(start)
start:
    sei
    ldx #3                  // the last of the four entries
!:  lda colours,x
    sta $0400,x
    dex
    bpl !-
main:
    lda $dc01
    and #3
    ora #$80                // $80-$83
    tay
    jsr paint
    jmp main
filler:
    .fill 90, NOP
paint:
    lda colours - $80,y
    sta $d020
    rts
    .fill 12, 0
colours:
    .byte 2, 5, 7, 14
