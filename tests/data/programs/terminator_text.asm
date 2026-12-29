// accessors: a zero-terminated string read by LDA text,X / BEQ (the zero belongs to the text),
// a table read with an unknown index (fallback, bounded by the next accessed base), and two
// parallel tables read with one unknown index in one loop
BasicUpstart2(start)
start:  ldx #0
print:  lda text,x
        beq printed
        sta $0400,x
        inx
        bne print
printed:
        lda $dc01
        and #$1f
        tax
        lda lookup,x
        sta $d020
        ldy $dc00
pair:   lda lows,y
        sta $fb
        lda highs,y
        sta $fc
        dey
        bne pair
        rts
text:   .text "hello"
        .byte 0
lookup: .byte 1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30,31,32
lows:   .byte 1,2,3,4,5,6
highs:  .byte 7,8,9,10,11,12
        .byte $ea
