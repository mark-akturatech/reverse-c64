// samplers: a 256-byte sine nothing reads with a known index (free bytes)
BasicUpstart2(start)
start:  rts
        .byte $ff, $13, $77
sine:   .fill 256, round(128 + 100 * sin(toRadians(i * 360 / 256)))
        .byte $ea, $13
