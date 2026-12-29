// split_sprites: four shapes on the 64-byte grid whose last byte (the pad byte no sprite
// shows) is an RTS the program calls: frames of 64, 64, 64 and 63 bytes
BasicUpstart2(start)
start:  lda #$0f
        sta $d015
        ldx #3
s1:     lda ptrs,x
        sta $07f8,x
        dex
        bpl s1
        jsr tail
        rts
ptrs:   .byte $80, $81, $82, $83
        .fill $2000 - *, 0
shapes: .for (var f = 0; f < 4; f++) {
            .for (var row = 0; row < 21; row++) .byte row + f, (row * 37) & $7e | $18, f + 1
            .if (f < 3) .byte 0
        }
tail:   rts
