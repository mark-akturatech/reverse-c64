// table_formulas: computed tables a person writes as one formula (expressive-source). Each is
// read by code so it is a data object; the pass must give back the formula its source uses.
BasicUpstart2(start)
.label p = $fb
start:  ldx #24
!:      lda row_lo,x            // a split row table read by one routine with one index
        sta p
        lda row_hi,x
        sta p+1
        dex
        bpl !-
        ldy #31
!:      lda colour_rows,y       // a .lohifill table of colour-RAM rows, read whole (one object)
        eor $0b
        sta $0b
        dey
        bpl !-
        ldx #95
!:      lda freq_lo,x           // a PAL note table
        sta $d400
        lda freq_hi,x
        sta $d401
        dex
        bpl !-
        ldx $0f
        lda tune_lo,x           // a note table from the rounded PAL clock (0.985 MHz), its
        sta $d407               // columns read with one index and nothing pairing them
        lda tune_hi,x
        sta $d408
        ldx $02
        lda sq_lo,x             // quarter squares, low and high bytes
        clc
        adc sq_hi,x
        sta $03
        ldx $04
        lda masks,x             // the one-bit masks and the two-bit masks
        ora masks2,x
        sta $05
        ldx $06
        lda xpos,x              // a stride that is not addresses
        sta $07
        lda left,x              // two neighbours with no pairing fact
        ora right,x
        sta $08
        ldx $09
        lda sine,x              // a sine, and a cosine read from a label at entry 64
        adc cosine,x
        sta $0a
        ldx $0c
        lda bitmap_rows,x       // a word table of bitmap rows, read as pointers
        sta p
        lda bitmap_rows+1,x
        sta p+1
        ldy #0
        lda (p),y
        sta $0d
        rts
row_lo: .fill 25, <($0400 + 40*i)
row_hi: .fill 25, >($0400 + 40*i)
colour_rows: .lohifill 16, $d800 + 40*i
freq_lo: .fill 96, <min($ffff, round(440 * pow(2, (i - 57) / 12) * 16777216 / 985248))
freq_hi: .fill 96, >min($ffff, round(440 * pow(2, (i - 57) / 12) * 16777216 / 985248))
tune_lo: .fill 96, <min($ffff, round(440 * pow(2, (i - 57) / 12) * 16777216 / 985000))
tune_hi: .fill 96, >min($ffff, round(440 * pow(2, (i - 57) / 12) * 16777216 / 985000))
sq_lo:  .fill 256, <floor(i*i/4)
sq_hi:  .fill 256, >floor(i*i/4)
masks:  .fill 8, 1 << i
masks2: .fill 4, $c0 >> (2*i)
xpos:   .fill 8, $10 + 8*i
left:   .fill 16, <($3000 + 3*i)
right:  .fill 16, >($3000 + 3*i)
sine:   .fill 64, round(128 + 100*sin(toRadians(i*360/256)))
cosine: .fill 192, round(128 + 100*sin(toRadians((i + 64)*360/256)))
bitmap_rows: .fillword 8, $e000 + 320*i
