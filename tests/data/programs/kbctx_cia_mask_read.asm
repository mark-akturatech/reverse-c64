// kb context: the same writes, and the read of $DD0D that acknowledges (clears) its flags
BasicUpstart2(start)
start:  lda #$7f
        sta $dd0d
        lda $dd0d
        lda #$18
        sta $d016
        rts
