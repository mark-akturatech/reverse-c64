// state: LDA #0 / BEQ always branches
BasicUpstart2(start)
start:  lda #0
        beq over
        .byte $02
over:   rts
