// walk: calls into the KERNAL are external edges with the KB name, not walked
BasicUpstart2(start)
start:  lda #'A'
        jsr $ffd2
        jsr $ffe4
        rts
