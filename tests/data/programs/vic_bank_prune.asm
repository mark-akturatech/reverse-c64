// vic_layout bank rule: the program stays in bank 0, so the sprite-shaped block at $5000 cannot
// be fetched by the VIC (beaten: not in a selected VIC bank), while the block at `frames`, copied
// into the bank at $2000 where a sprite pointer names it, keeps `sprites` from the copy
BasicUpstart2(start)
start:  lda far
        ldx #63
loop:   lda frames,x
        sta $2000,x
        dex
        bpl loop
        lda #$80
        sta $07f8
        lda #$01
        sta $d015
        rts
.macro shape() {
        .byte %00000000, %01111110, %00000000
        .byte %00000011, %11111111, %11000000
        .byte %00001111, %11111111, %11110000
        .byte %00011111, %11111111, %11111000
        .byte %00111111, %11111111, %11111100
        .byte %00111100, %11111111, %00111100
        .byte %01111100, %11111111, %00111110
        .byte %01111111, %11111111, %11111110
        .byte %01111111, %11111111, %11111110
        .byte %01111111, %11100111, %11111110
        .byte %01111111, %11100111, %11111110
        .byte %01111111, %11111111, %11111110
        .byte %01111011, %11111111, %11011110
        .byte %00111101, %11111111, %10111100
        .byte %00111110, %01111110, %01111100
        .byte %00011111, %10000001, %11111000
        .byte %00001111, %11111111, %11110000
        .byte %00000011, %11111111, %11000000
        .byte %00000000, %01111110, %00000000
        .byte %00000000, %00000000, %00000000
        .byte %00000000, %00000000, %00000000
        .byte 0
}
frames: shape()
        *=$5000 "far"
far:    shape()
