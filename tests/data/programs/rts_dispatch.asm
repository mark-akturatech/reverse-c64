// vector_tracking: PHA / PHA / RTS with immediates: the target is the pushed word + 1
BasicUpstart2(start)
start:  lda #>(target-1)
        pha
        lda #<(target-1)
        pha
        rts
target: inc $d020
        rts
