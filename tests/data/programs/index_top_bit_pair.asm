// Two tables read by one index that carries its top bit: the first operand lies in code, the
// second in data. A third read, after the index changed, is another table's own.
BasicUpstart2(start)
start:
    sei
    ldx #3                  // both tables at their true bases
!:  lda colours,x
    sta $0400,x
    lda shades,x
    sta $0428,x
    dex
    bpl !-
main:
    lda $dc01
    and #3
    ora #$80                // $80-$83
    tay
    jsr paint
    jmp main
paint:
    lda colours - $80,y
    sta $d020
    lda shades - $80,y
    sta $d021
    lda $dc00
    and #3
    tay
    lda shades - $80,y      // `marks`, by an index without the top bit
    sta $d022
    rts
    .fill start + $44 - *, 0
marks:                      // (shades - $80)
    .byte 1, 2, 3, 4
    .fill start + $84 - *, 0
colours:
    .byte 2, 5, 7, 14
    .fill start + $c4 - *, 0
shades:
    .byte 9, 11, 12, 6
