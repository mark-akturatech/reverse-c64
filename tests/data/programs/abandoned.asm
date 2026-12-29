// islands: a clean routine that nothing references and that touches no cell the program uses
BasicUpstart2(start)
start:  lda #1
        sta $d020
        rts
old:    ldx #7
oloop:  lda #3
        sta $c100,x
        dex
        bpl oloop
        rts
