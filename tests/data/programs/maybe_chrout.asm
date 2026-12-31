// banking: a call to $FFD2 under an unknown $01 is the KERNAL's: no RAM below it holds code
BasicUpstart2(start)
start:  lda $dc01
        and #$07
        ora #$30
        sta $01
        lda #'A'
        jsr $ffd2
        lda #$37
        sta $01
        rts
