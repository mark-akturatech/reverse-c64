// resolve: a cell the code reads and writes only by its address, with no index, has no
// accessor extent (a reference is not an extent). It is still a variable, never `unknown`
BasicUpstart2(start)
start:  lda flag
        eor #1
        sta flag
        sta $d020
        jmp start
        .byte $12, $34, $56
flag:   .byte 0
        .byte $78, $9a, $bc
