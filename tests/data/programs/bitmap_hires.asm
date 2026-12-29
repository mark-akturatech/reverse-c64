// split_bitmap: a hires bitmap at $2000 shown with the screen at $0400. The file holds the
// whole 8K, so the 192 bytes after the 8,000 the VIC shows are loaded too
BasicUpstart2(start)
start:  lda #$3b
        sta $d011
        lda #$18
        sta $d018
        rts
        * = $2000 "bitmap"
bitmap: .fill 8000, <(i * 5 + (i >> 6))
        .fill 192, $55
