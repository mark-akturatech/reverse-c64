// filler_variable: a cell the program stores to at the start of a run of zeros, and a run of
// zeros it only reads (packet-truth D4). `param` starts 32 zero bytes and `start` writes it
// directly; `quiet` starts 32 zero bytes that are only read, and `table` is written only through
// an index.
BasicUpstart2(start)
start:  lda #$04
        sta param
        lda quiet
        sta $d020
        ldx $dc00
        sta table,x
        lda param
        sta $d021
loop:   jmp loop
param:  .fill 32, 0
quiet:  .fill 32, 0
table:  .fill 32, 0
