// loops: four stores in one DEX / BNE loop clear $0400-$07FF (256 each)
BasicUpstart2(start)
start:  lda #$20
        ldx #0
clr:    sta $0400,x
        sta $0500,x
        sta $0600,x
        sta $0700,x
        dex
        bne clr
        rts
