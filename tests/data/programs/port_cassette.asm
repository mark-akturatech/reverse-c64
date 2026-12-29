// state: $01 bit 4 is the cassette sense line, an input the hardware drives: a stored $37 does
// not read back there, so both arms of the BEQ are walked
BasicUpstart2(start)
start:  lda #$37
        sta $01
        lda $01
        and #$10
        beq pressed
        inc $d020
        rts
pressed:
        inc $d021
        rts
