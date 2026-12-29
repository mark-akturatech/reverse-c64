// state: the decimal flag where nothing sets it. `away` leaves for code nothing knows, which
// gives every flag up. No instruction of this program sets D (there is no `SED`, and no status
// byte with bit 3 set is pulled), so D is still clear after the call: `ADC #40` is binary and
// its sum is known (`$19` plus 40 is `$41`; in decimal mode it would be `$47`).
BasicUpstart2(start)
start:  jsr away
        clc
        lda #$19
        adc #40
sum:    sta $fb
        rts
away:   jmp ($0334)
