// kb-patterns: a plain memory copy with no chip register, ROM call or vector: no technique.
BasicUpstart2(start)
start:  ldx #$00
copy:   lda src,x
        sta dst,x
        inx
        cpx #$10
        bne copy
        rts
src:    .fill 16, i
dst:    .fill 16, 0
