// split_sprites: eight multicolour shapes the VIC fetches side by side ($2000-$21FF, pointers
// $80-$87 copied from a table): one sprite set of 8 frames of 64 bytes, drawn multicolour
BasicUpstart2(start)
start:  lda #$ff
        sta $d015
        sta $d01c
        lda #$05
        sta $d025
        lda #$02
        sta $d026
        ldx #7
s1:     lda ptrs,x
        sta $07f8,x
        dex
        bpl s1
        rts
ptrs:   .byte $80, $81, $82, $83, $84, $85, $86, $87
        .fill $2000 - *, 0
shapes: .for (var f = 0; f < 8; f++) {
            .for (var row = 0; row < 21; row++) .byte row + f, (row * 37) & $7e | $18, f + 1
            .byte 0
        }
