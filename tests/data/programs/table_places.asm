// A table of records that code reaches entry by entry: the distance says which entry and field.
* = $1000
start:  ldx #$0f
clear:  lda first,x
        sta moves,x
        dex
        bpl clear
loop:   lda moves + 2
        ora #$80
        sta moves + 18
        lda moves + 16
        sta $d000
        lda moves + 1
        sta $d001
        inc moves + 3
        jmp loop
first:  .byte 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16
moves:  .fill 32, i
