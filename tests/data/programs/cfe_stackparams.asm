// `show` takes three bytes pushed before the call: it pulls its return address, the three
// parameters, and pushes the address back. Its caller's own RTS then returns normally.
BasicUpstart2(start)
start:  jsr draw
        inc $d020
        jmp start
draw:   lda #5
        pha
        lda #7
        pha
        lda #3
        pha
        jsr show
        rts
show:   pla
        sta $fb
        pla
        sta $fc
        pla
        sta $d020
        pla
        sta $d021
        pla
        sta $d418
        lda $fc
        pha
        lda $fb
        pha
        rts
