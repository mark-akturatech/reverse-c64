// walk: a later branch lands in the middle of an earlier block, which splits there
BasicUpstart2(start)
start:  ldx #3
        lda #0
mid:    sta $0400,x
        dex
        bne mid
        rts
