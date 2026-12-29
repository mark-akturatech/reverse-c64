// code: the BEQ's offset comes from the keyboard port, so its target is unknown
BasicUpstart2(start)
start:  lda $dc01
        sta br + 1
        lda #$00
br:     beq t1
        rts
t1:     inc $d020
        rts
