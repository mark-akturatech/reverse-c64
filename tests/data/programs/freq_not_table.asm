// samplers, negative: two rising columns that are neither a semitone series nor rows of one
// stride (the steps grow, but not by the twelfth root of two)
BasicUpstart2(start)
start:  rts
        .byte $ff, $13, $77
not_lo: .fill 24, <(268 + i * i * 9)
not_hi: .fill 24, >(268 + i * i * 9)
        .byte $ea, $13
