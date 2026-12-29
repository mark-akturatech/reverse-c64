// detectors (sprite run): four shapes kept right behind the code, off the 64-byte grid.
// Nothing reads them here, so only their form says what they are
BasicUpstart2(start)
start:  ldx #3
!:      lda table,x
        sta $d020,x
        dex
        bpl !-
        rts
table:  .byte 6, 14, 3, 1
shapes:
        .for (var f = 0; f < 4; f++) {
            .fill 63, <((i + f) * 37 + (i >> 2))
            .byte 0
        }
end:    .byte $60
