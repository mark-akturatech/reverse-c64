// detectors: bytes no code explains: padding, PETSCII text, a sprite, and a 2K charset; and a
// sprite-shaped block that a SID player reads (the sink kind wins over the sprite guess)
BasicUpstart2(start)
start:  ldx #63
play:   lda tune,x
        sta $d400,x
        dex
        bpl play
        rts
        .fill 40, 0                      // padding
        .encoding "petscii_mixed"
        .text "PRESS FIRE TO START"      // text
        .byte 0
        .align 64
sprite: .for (var row = 0; row < 21; row++) .byte 0, (row * 37) & $7e | $18, 0
        .byte 0
        .align 64
tune:   .for (var row = 0; row < 21; row++) .byte 0, (row * 11) & $7e | $42, 0
        .byte 0
        .align $800
        .fill $2000 - *, 0
chars:  .fill $100, (i & 7) == 7 ? 0 : (i * 13) & $ff | 1
        .fill 8, 0                       // the space glyph is blank
        .fill $6f8, (i * 29) & $ff | 1
