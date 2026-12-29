// kb context: RAM under the KERNAL and under I/O, a KERNAL zero-page cell reused, a mid-routine ROM call
BasicUpstart2(start)
start:  jsr $e3af
        sei
        lda #$35
        sta $01
        lda $e000
        sta $a0
        lda #$34
        sta $01
        sta $d020
        lda #$37
        sta $01
        cli
        rts
