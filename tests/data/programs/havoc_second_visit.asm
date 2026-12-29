// machine state: a state that a store through an unknown pointer has made unknown is not covered
// by an earlier state without that store. `wipe` reaches `poll` a second time, after the store,
// with the same registers and flags as the first; if that visit is dropped as nothing new, the
// store never reaches the RTS and the caller still believes `marker` holds $05.
BasicUpstart2(start)
start:  lda #$05
        sta marker
        jsr wipe
after:  lda marker
        sta $d020
        rts
wipe:   ldy #0
again:  lda #0
        ldx #0
poll:   bit $dc01
        bmi done
        sta ($fb),y
        jmp again
done:   rts
marker: .byte 0
