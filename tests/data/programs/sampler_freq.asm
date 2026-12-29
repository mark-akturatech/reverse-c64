// samplers: 36 SID frequencies a semitone apart, low column then high column (free bytes)
BasicUpstart2(start)
start:  rts
        .byte $ff, $13, $77
freq_lo: .fill 36, <round(268 * pow(2, i / 12))
freq_hi: .fill 36, >round(268 * pow(2, i / 12))
        .byte $ea, $13
