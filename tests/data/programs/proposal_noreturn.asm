// proposals: `bail` drops its own return address with TSX/TXS and returns to its caller's
// caller, so the bytes after the JSR to it are never run (the stack pointer goes through an
// addition the walk's stack model does not follow, so only a proposal says so)
BasicUpstart2(start)
start:  inc $d020
        jsr bail
junk:   .byte $02, $ff
bail:   tsx
        txa
        clc
        adc #2
        tax
drop:   txs
        rts
