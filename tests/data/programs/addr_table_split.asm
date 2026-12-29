// address_tables: three routines nothing calls, and their addresses split into a low-byte table
// and a high-byte table that no code reads. Each routine gets a reference from its table entry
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
lows:   .byte <one, <two, <three
highs:  .byte >one, >two, >three
        .byte 0, 0, 0
flag:   .byte 0
