// a PRG that loads at $0800, as `LOAD"X",8,1` keeps it: the zero byte BASIC wants before its
// text, then a BASIC line at $0801 whose SYS starts the code
*=$0800
        .byte 0
BasicUpstart2(start)
start:  lda #1
        sta $d020
loop:   jmp loop
