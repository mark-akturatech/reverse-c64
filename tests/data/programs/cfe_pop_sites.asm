// A routine that drops its return address, called from two routines: each caller returns to
// its own caller at its call, and neither call continues after its `JSR`.
BasicUpstart2(start)
start:  jsr one
        inc $d020
        jsr two
        inc $d021
        jmp start
one:    lda #1
        jsr drop
        .byte $02,$02           // never runs
two:    lda #2
        jsr drop
        .byte $02,$02,$02       // never runs
drop:   pla
        pla
        sta $d418
        rts
