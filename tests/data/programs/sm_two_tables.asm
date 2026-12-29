// idioms: one vector cell filled from two tables, at two places (a table per game phase). The
// one jump through it takes the entries of both
BasicUpstart2(start)
start:  ldx #1
l1:     txa
        asl
        tay
        lda fa,y
        sta v
        lda fa+1,y
        sta v+1
        jsr go
        dex
        bpl l1
        ldx #1
l2:     txa
        asl
        tay
        lda fb,y
        sta v
        lda fb+1,y
        sta v+1
        jsr go
        dex
        bpl l2
        rts
go:     jmp (v)
a0:     lda #1
        rts
a1:     lda #2
        rts
b0:     lda #3
        rts
b1:     lda #4
        rts
v:      .word 0
fa:     .word a0, a1
fb:     .word b0, b1
