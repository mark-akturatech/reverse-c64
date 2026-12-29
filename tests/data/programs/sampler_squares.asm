// samplers: the low bytes of i * i / 4 for the multiply-by-table trick (free bytes)
BasicUpstart2(start)
start:  rts
        .byte $ff, $13, $77
sq_lo:  .fill 256, <floor(i * i / 4)
        .byte $ea, $13
