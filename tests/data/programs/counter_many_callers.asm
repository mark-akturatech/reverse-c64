// widening: one routine called with nine different values of A: more than 8 values on entry
BasicUpstart2(start)
start:  lda #1
        jsr put
        lda #2
        jsr put
        lda #3
        jsr put
        lda #4
        jsr put
        lda #5
        jsr put
        lda #6
        jsr put
        lda #7
        jsr put
        lda #8
        jsr put
        lda #9
        jsr put
        rts
put:    sta $0400
        rts
