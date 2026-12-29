// split_charset: $D018 selects the set at $2000, but the program's code starts at $2100, so
// only 32 glyphs are character data
BasicUpstart2(start)
start:  lda #$18
        sta $d018
        jmp tail
        * = $2000 "glyphs"
glyphs: .fill 32 * 8, <(i * 37 + (i >> 3))
        * = $2100 "tail"
tail:   inc $d020
        jmp tail
