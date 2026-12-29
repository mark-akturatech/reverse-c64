// split_bitmap: a Koala picture in memory at $6000 (bitmap, screen, colour, background). The
// VIC shows the bitmap in bank 1; the screen part is copied to $4400, the colour part to
// colour RAM and the last byte is the background colour
BasicUpstart2(start)
.label pic = $6000
start:  lda $dd00
        and #$fc
        ora #$02
        sta $dd00
        lda #$3b
        sta $d011
        lda #$18
        sta $d016
        sta $d018
        lda pic + 10000
        sta $d021
        ldx #0
!:      lda pic + 8000,x
        sta $4400,x
        lda pic + 8000 + $100,x
        sta $4500,x
        lda pic + 8000 + $200,x
        sta $4600,x
        lda pic + 9000,x
        sta $d800,x
        lda pic + 9000 + $100,x
        sta $d900,x
        lda pic + 9000 + $200,x
        sta $da00,x
        inx
        bne !-
        ldx #$e7
!:      lda pic + 8000 + $300,x
        sta $4700,x
        lda pic + 9000 + $300,x
        sta $db00,x
        dex
        cpx #$ff
        bne !-
        rts
        * = pic "koala"
        .fill 8000, <(i * 5 + (i >> 6))
        .fill 1000, <(i * 3)
        .fill 1000, mod(i, 16)
        .byte 6
