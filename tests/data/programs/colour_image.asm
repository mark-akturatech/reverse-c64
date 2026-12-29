// split_screen: a 1,000-byte screen image and a 1,000-byte colour image, copied to the
// screen and to colour RAM in four pages
BasicUpstart2(start)
start:  ldx #0
!:      lda chars,x
        sta $0400,x
        lda chars+$100,x
        sta $0500,x
        lda chars+$200,x
        sta $0600,x
        lda cols,x
        sta $d800,x
        lda cols+$100,x
        sta $d900,x
        lda cols+$200,x
        sta $da00,x
        inx
        bne !-
        ldx #$e7
!:      lda chars+$300,x
        sta $0700,x
        lda cols+$300,x
        sta $db00,x
        dex
        cpx #$ff
        bne !-
        rts
chars:  .fill 1000, mod(i * 3, 64)
cols:   .fill 1000, mod(i, 16)
