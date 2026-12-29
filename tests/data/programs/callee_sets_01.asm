// summaries: the callee sets $01 to $35; the caller sees $35 after the JSR, so the RAM under the
// KERNAL is read as RAM
BasicUpstart2(start)
start:  sei
        jsr bank_out
        lda $01
        sta $0400
        lda #$37
        sta $01
        cli
        rts
bank_out:
        lda #$35
        sta $01
        rts
