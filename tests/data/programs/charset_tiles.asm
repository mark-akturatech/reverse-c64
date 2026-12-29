// split_charset: 2x2 tiles. A lo/hi table names each 4-byte tile; `draw` copies one to the
// screen. The tile table is screen data read in records of four
BasicUpstart2(start)
.label p = $fb
start:  ldx #5
!:      jsr draw
        dex
        bpl !-
        rts
draw:   lda tile_lo,x
        sta p
        lda tile_hi,x
        sta p+1
        ldy #3
!:      lda (p),y
        sta $0400,y
        dey
        bpl !-
        rts
tile_lo: .fill 6, <(tiles + i * 4)
tile_hi: .fill 6, >(tiles + i * 4)
tiles:  .fill 24, $40 + i
