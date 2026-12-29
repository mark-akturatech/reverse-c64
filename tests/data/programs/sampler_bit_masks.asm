// samplers: the eight single-bit masks, read with an index of 0..7 (an accessor bounds the
// table; nothing gives it a kind)
BasicUpstart2(start)
start:  lda $02
        and #7
        tax
        lda masks,x
        ora $03
        sta $03
        rts
masks:  .byte 1, 2, 4, 8, 16, 32, 64, 128
