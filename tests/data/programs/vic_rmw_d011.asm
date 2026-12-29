// vic_layout: the only $D011 store clears the raster bit and keeps the rest, so the screen
// stays in the text mode the machine starts in and $D018 selects a charset, not a bitmap
BasicUpstart2(start)
start:  lda $d011
        and #$7f
        sta $d011
        lda #$18
        sta $d018
        rts
        * = $2000 "glyphs"
glyphs: .fill 256, <(i * 37 + (i >> 3))
