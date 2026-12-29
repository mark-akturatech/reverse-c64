// walk: a JSR to a routine that never returns, followed by a JAM byte that is not code
BasicUpstart2(start)
start:  jsr forever
        .byte $02, $ff
forever:
        inc $d020
        jmp forever
