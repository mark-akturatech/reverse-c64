// Code nothing is seen to call, in an image that holds bytes beneath the chips.
BasicUpstart2(start)
start:  lda #6
        sta $d020
        sta score
        inc score
        jmp start

cold:   sty $d012
        lda $d011
        and #$7f
        sta $d011
        lda score
        clc
        adc #10
        sta score
        rts
score:  .byte 0

*=$d000
        .fill 64, 0
