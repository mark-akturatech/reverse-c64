// sandbox: the routine banks the KERNAL out and reads $E000: the RAM byte there, not the ROM
BasicUpstart2(start)
start:  lda #$35
        sta $01
        lda $e000
        sta seen
        lda #$37
        sta $01
        rts
seen:   .byte $ff
