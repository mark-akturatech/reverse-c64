// vic_layout: the bank lines are inputs ($DD02 = $3C), so the $00 in $DD00 does not reach
// them: they read as 1 and the bank is $0000, not $C000
BasicUpstart2(start)
start:  lda #$3c
        sta $dd02
        lda #$00
        sta $dd00
        rts
