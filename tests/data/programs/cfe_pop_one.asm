// A routine that pulls one byte of its return address and returns: its RTS pulls the return
// address's high byte and its caller's low byte. Where it goes is not known statically.
BasicUpstart2(start)
start:  jsr parent
        inc $d020
        jmp start
parent: jsr child
        inc $d021               // reached only on a guess
        rts
child:  pla
        lda #5
        sta $d021
        rts
