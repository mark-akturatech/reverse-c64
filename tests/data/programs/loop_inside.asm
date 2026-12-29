// routines: a loop inside a routine stays one routine
BasicUpstart2(start)
start:  jsr wait
        rts
wait:   ldy #10
w1:     ldx #0
w2:     dex
        bne w2
        dey
        bne w1
        rts
