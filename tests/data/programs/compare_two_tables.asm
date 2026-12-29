// One compare reached with a byte of either of two tables, one of which counts down in place:
// its value is no entry, whichever path is looked at first (index-sets).
BasicUpstart2(start)

start:
    ldx $02
    lda $dc01
    bmi other
    lda kinds,x
    jmp test
other:
    lda timers,x
test:
    cmp #7
    beq hit
    dec timers,x
    rts
hit:
    inc $d020
    rts

kinds:
    .byte 7, 1, 4, 7
timers:
    .byte 9, 8, 7, 6
