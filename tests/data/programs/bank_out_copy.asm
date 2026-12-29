// banking: with $01 = $35 the code at $E000 is RAM, copied there first
BasicUpstart2(start)
start:  sei
        lda #$35
        sta $01
        ldx #0
copy:   lda payload,x
        sta $e000,x
        inx
        cpx #16
        bne copy
        jsr $e000
        lda #$37
        sta $01
        cli
        rts
payload:
.pseudopc $e000 {
        inc $d020
        rts
}
        .fill 14, 0
