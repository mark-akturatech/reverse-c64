// kb context (ai-routines): the banking port is $35 or $37 when $A000 and $E000 are read, so the
// BASIC and KERNAL ROM cards must not be selected (only the RAM under them); with $37 known the
// KERNAL card is.
BasicUpstart2(start)
start:  sei
        ldx $fb
        lda ports,x
        sta $01
        lda $a000
        sta $fc
        lda $e000
        sta $fd
        lda #$37
        sta $01
        lda $e000
        sta $fe
        cli
        rts
ports:  .byte $35, $37
