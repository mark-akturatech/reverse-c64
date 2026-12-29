// sandbox: an init routine and a play routine run in sequence on one machine
BasicUpstart2(start)
start:  jsr init
        jsr play
        rts
init:   lda #0
        sta count
        rts
play:   inc count
        lda $d012
        rts
count:  .byte $ff
