// Code copied into zero page and called there (control-flow-edges regression).
BasicUpstart2(start)
start:  ldx #3
cp:     lda src,x
        sta $80,x
        dex
        bpl cp
loop:   jsr $80
        jmp loop
src:    inc $d020
        rts
