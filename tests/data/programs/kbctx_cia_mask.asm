// kb context: a CIA 2 interrupt mask write that never reads the register, and a decoded $D016 write
BasicUpstart2(start)
start:  lda #$7f
        sta $dd0d
        lda #$18
        sta $d016
        rts
