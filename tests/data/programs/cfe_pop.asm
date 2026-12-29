// `child` pulls its own return address and returns: to its caller's caller. The call to it
// does not continue; `parent` returns at that call, and start goes on after `jsr parent`.
BasicUpstart2(start)
start:  jsr parent
        inc $d020
        jmp start
parent: jsr child
        .byte $02,$02,$02      // never runs: child returns to start's caller
child:  pla
        pla
        lda #5
        sta $d021
        rts
