// banking: $34 maps RAM everywhere, but the DDR then makes HIRAM (bit 1) an input, pulled high:
// the PLA sees %110 and $FFD2 is the KERNAL's CHROUT
BasicUpstart2(start)
start:  lda #$34
        sta $01
        lda #$2d
        sta $00
        lda #'A'
        jsr $ffd2
        lda #$2f
        sta $00
        lda #$37
        sta $01
        rts
