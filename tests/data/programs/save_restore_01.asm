// summaries: the callee saves $01, changes it and restores it: "preserves"
BasicUpstart2(start)
start:  jsr work
        rts
work:   lda $01
        pha
        lda #$35
        sta $01
        inc $d020
        pla
        sta $01
        rts
