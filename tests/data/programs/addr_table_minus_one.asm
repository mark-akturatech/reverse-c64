// address_tables: three routines nothing calls, and a table of their addresses minus one (the
// RTS dispatch form) that no code reads. The table makes them inferred code, never proven
// entries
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
table:  .word one - 1, two - 1, three - 1
        .byte 0, 0, 0
flag:   .byte 0
