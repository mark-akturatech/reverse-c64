// vic_layout: two routines, each with its own bank and $D018; neither runs under the other's
// state, so the layouts are bank $4000 with $18 and bank $0000 with $15, not the four of the
// cross product
BasicUpstart2(start)
start:  lda $dc01
        beq low
        jsr high
        rts
low:    jsr lowset
        rts
high:   lda #$96
        sta $dd00
        lda #$18
        sta $d018
        rts
lowset: lda #$97
        sta $dd00
        lda #$15
        sta $d018
        rts
