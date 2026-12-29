// address_tables: two addresses in a row are not a table (three hits are the minimum): the
// routines stay islands and nothing walks them
BasicUpstart2(start)
start:  lda #1
        sta flag
        rts
one:    lda flag
        eor #1
        sta flag
        lda #0
        sta $d020
        rts
two:    lda flag
        asl
        sta flag
        lda #2
        sta $d021
        rts
three:  lda flag
        lsr
        sta flag
        lda #3
        sta $d020
        rts
        .byte 0, 0, 0
table:  .word one, two, 0
        .byte 0, 0, 0
flag:   .byte 0
