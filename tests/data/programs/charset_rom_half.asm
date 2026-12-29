// split_charset: a 2K set at $2000 whose second 1K is the character ROM's (the test's stand-in
// ROM, `charset_rom_half.roms/chargen`, holds the same formula)
BasicUpstart2(start)
start:  lda #$18
        sta $d018
        rts
        * = $2000 "glyphs"
glyphs: .fill 1024, <(i * 37 + (i >> 3))
        .fill 1024, <((i + 1024) * 7 + 3 + ((i + 1024) >> 8) * 13)
