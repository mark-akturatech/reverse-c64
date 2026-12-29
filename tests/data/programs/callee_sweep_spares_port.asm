// state: a callee's store that sweeps zero page (`STA $00,X`, X not known) spares the port in
// the caller too, as the same store does inside the routine. Joined into the caller's `$00/$01`
// after the call, the unknown value made every banking question after it unanswerable
BasicUpstart2(start)
start:  ldx $dc04
        jsr clr
after:  lda $d012
        sta $d020
        rts
clr:    lda #$00
        sta $00,x
        rts
